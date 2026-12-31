"""EXP-1: a number (a batch's, an experiment's) counts every stored row, whoever asks. In the world of tests/world.py the
newest batches and the only experiment are a sealed trial's: a person outside it was handed a number already taken, so
nobody outside could stock a new batch (a server error, the arrived fish recorded nowhere) or make an experiment."""
import uuid
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse

from core import sealing
from core.codes import next_code
from farm.models import Batch

from .. import services
from ..models import Experiment
from . import world


class NumbersPastTheSealTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        rights = world.area_perms(actions=('view', 'add'), exclude_apps=('reports',))
        cls.worker = world.person('worker', *rights)                                             # outside X
        cls.overseer = world.person('overseer', *rights, 'experiments.oversee_experiment')

    def stored(self, model):
        with sealing.system('a test: the numbers as stored'):
            return set(model.all_objects.values_list('code', flat=True))

    def test_the_next_number_is_one_nobody_has_whoever_asks(self):
        for model in (Batch, Experiment):
            # (of the year they are numbered by: in January the world's fish came in last year's December)
            prefix = max(self.stored(model)).rpartition('-')[0] + '-'
            taken = {code for code in self.stored(model) if code.startswith(prefix)}
            expected = f'{prefix}{max(int(code[len(prefix):]) for code in taken) + 1:03d}'
            for user in (self.worker, self.overseer, self.lead, self.boss):
                with self.subTest(model=model.__name__, user=user.username), world.as_person(user):
                    self.assertEqual(next_code(model, prefix), expected)

    def test_a_person_outside_the_trial_stocks_a_new_batch(self):
        before = self.stored(Batch)
        self.client.force_login(self.worker)
        sent = self.client.post(reverse('farm:stock_input'), {
            'token': str(uuid.uuid4()), 'species': str(self.salmon.pk), 'input_stage': 'fry', 'origin': 'own_hatchery',
            'input_date': self.today.isoformat(), 'count': '10', 'avg_weight_g': '50', 'supplier': '', 'name': '',
            'medicine_before': 'none',
            'units-TOTAL_FORMS': '1', 'units-INITIAL_FORMS': '0', 'units-MIN_NUM_FORMS': '0',
            'units-MAX_NUM_FORMS': '50', 'units-0-unit': str(self.open_tank.pk), 'units-0-count': '10'})
        self.assertEqual(sent.status_code, 302, getattr(sent, 'context', None) and sent.context['form'].errors)
        self.assertEqual(len(self.stored(Batch) - before), 1)

    def test_a_person_outside_the_trial_makes_and_copies_an_experiment(self):
        before = self.stored(Experiment)
        self.client.force_login(self.researcher)
        sent = self.client.post(reverse('experiments:experiment_create'), {
            'entry_key': str(uuid.uuid4()), 'name': 'Other trial', 'species': str(self.salmon.pk),
            'site': str(self.site.pk), 'hypothesis': 'h', 'primary_endpoint': 'bfcr',
            'starts_on': (self.today + timedelta(days=7)).isoformat(), 'duration_days': '56', 'notes': ''})
        self.assertEqual(sent.status_code, 302)
        with world.as_person(self.researcher):
            made = Experiment.objects.get(name='Other trial')
            services.copy(self.researcher, made, 'Its copy')
        self.assertEqual(len(self.stored(Experiment) - before), 2)
