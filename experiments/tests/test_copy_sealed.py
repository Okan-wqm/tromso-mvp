"""A copy of a confidential experiment, opened to everyone by its lead (EXP-5): the copy's page named the source ("Copied from
E-… · its name") and the copy's log showed the source's hypothesis, notes and design word for word to people for whom the
source does not exist."""
import uuid

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import translation

from core.models import AuditLog

from .. import design, services
from ..models import Experiment, Member
from ..resources import allocation_banner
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

    def written(self, copy, **words):
        client = self.as_(self.lead)
        url = reverse('experiments:experiment_edit', args=[copy.pk])
        with world.as_person(self.lead):
            data = world.sent(client.get(url).context['form'], **words,
                              version=str(Experiment.objects.get(pk=copy.pk).version))
        self.assertRedirects(client.post(url, data), reverse('experiments:experiment_list'), fetch_redirect_response=False)

    def rewritten_and_opened(self):
        """The lead writes the copy's own words over the source's in two sittings, through the form and the design's service,
        and opens it."""
        self.written(self.copy, hypothesis='XQZ hypothesis, half rewritten')
        self.written(self.copy, hypothesis='Ours', notes='Ours too')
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
                self.assertNotIn('XQZ', world.page_text(page))

    def logged(self, user, *entities):
        """[(what, its name, {label: (before, after)})] of the entries about these records, as the log shows them to `user`."""
        from core import audit
        with world.as_person(user), translation.override('en'):
            shown = audit.sealed_out(AuditLog.objects.filter(entity_id__in=[str(pk) for pk in entities]))
            return [(entry.entity_type, entry.entity_label, {label: (old, new) for label, old, new in entry.shown_changes()})
                    for entry in shown.order_by('created_at', 'pk')]

    def test_a_part_taken_out_of_the_design_is_named_to_who_may_read_the_source_alone(self):
        """The entry of a deleted level, group or replicate has its name, the source's, as its label."""
        with world.as_person(self.lead):
            levels = [level.pk for factor in design.load(self.copy).factors for level in factor.levels.all()]
        self.rewritten_and_opened()
        gone = self.logged(self.lead, *levels)
        self.assertTrue(gone)
        self.assertTrue(all('XQZ' in label for _what, label, _changes in gone), gone)
        self.assertEqual(self.logged(self.researcher, *levels), [])

    def test_the_words_of_the_sources_own_source_stay_with_it(self):
        """A copy of a copy: the one between is opened, and its readers are not shown the first one's words in the last."""
        with world.as_person(self.lead):
            last = services.copy(self.lead, Experiment.objects.get(pk=self.copy.pk), 'A copy of the copy')
            Member.objects.create(experiment=last, user=self.lead, role='lead')
        self.rewritten_and_opened()
        self.written(last, hypothesis='Another', notes='')
        with world.as_person(self.lead):
            services.set_audience(self.lead, Experiment.objects.get(pk=last.pk), 'open')
        outside, inside = self.logged(self.researcher, last.pk), self.logged(self.lead, last.pk)
        self.assertNotIn('XQZ', str(outside))
        self.assertIn('A public copy', outside[0][2]['Copied from'][1])
        self.assertIn('XQZ', inside[0][2]['Hypothesis'][1])

    def test_the_groups_of_a_copys_places_are_told_to_who_may_read_the_source_alone(self):
        """A draft's places name its groups, whose names came from the source; so did the banner of a deal, for ever."""
        with world.as_person(self.lead):
            copy = Experiment.objects.get(pk=self.copy.pk)
            values = services.sealed_with_source(copy, {'Places': 'XQZ low R1: T-01'})
            self.assertEqual(values['Places']['words'], 'XQZ low R1: T-01')
            self.assertEqual(values['Places']['else'], {'msgid': NOT_SHARED})
            services.set_audience(self.lead, copy, 'open')
            opened = Experiment.objects.get(pk=self.copy.pk)
            self.assertEqual(services.sealed_with_source(opened, {'Places': 'A R1: T-01'}), {'Places': 'A R1: T-01'})
            replicate = design.load(opened).groups[0].replicates.first()
        opened.allocation_method, opened.allocation_seed = 'sha256_v1', 7
        opened.allocation_deal = [{'group': 'XQZ old name', 'number': 1, 'replicate': str(replicate.pk), 'code': 'T-01'},
                                  {'group': 'XQZ gone', 'number': 1, 'replicate': str(uuid.uuid4()), 'code': 'T-02'}]
        with world.as_person(self.lead), translation.override('en'):
            said = allocation_banner(opened)
        self.assertNotIn('XQZ old name', said)
        self.assertIn(f'{replicate}: T-01; –: T-02', said)

    def test_the_form_proposes_no_confidential_name(self):
        """The log keeps a copy's first name as it was typed: "XQZ diet trial (copy)" was the one proposed."""
        client = self.as_(self.lead)
        url = reverse('experiments:experiment_copy', args=[self.experiment.pk])
        self.assertEqual(client.get(url).context['form'].initial['name'], '')
        Experiment.objects.filter(pk=self.experiment.pk).update(audience='open')
        with translation.override('en'):
            self.assertIn('(copy)', client.get(url).context['form'].initial['name'])

    def test_the_log_tells_none_of_the_sources_words_and_keeps_them_for_who_may_read_it(self):
        self.rewritten_and_opened()
        with translation.override('en'):
            self.assertNotIn('XQZ', world.page_text(self.as_(self.researcher).get(reverse('core:activity_log'))))

        def read(user):
            with world.as_person(user), translation.override('en'):
                return [{label: (old, new) for label, old, new in entry.shown_changes()}
                        for entry in AuditLog.objects.filter(entity_type='experiment', entity_id=str(self.copy.pk))
                        .order_by('created_at', 'pk')]
        outside, inside = read(self.researcher), read(self.lead)
        created = outside[0]
        for label in ('Copied from', 'Hypothesis', 'Notes', 'Design'):
            self.assertEqual(created[label][1], NOT_SHARED, label)
            self.assertIn('XQZ', inside[0][label][1], label)              # the design too: copied before the lead is its team
        self.assertNotIn('XQZ', str(outside))
        # Written while the copy was not open: which words are still the source's nobody can tell, so none are shown to who may
        # not read it. What the copy says now is on its page.
        changed = {label: pair for entry in outside[1:] for label, pair in entry.items()}
        for label in ('Hypothesis', 'Notes', 'Design'):
            self.assertEqual(changed[label], (NOT_SHARED, NOT_SHARED), label)
        self.assertEqual({label: pair for entry in inside[1:] for label, pair in entry.items()}['Hypothesis'],
                         ('XQZ hypothesis, half rewritten', 'Ours'))
