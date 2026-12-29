"""Typed numbers through the farm's own pages (core/numbers.py; audit STK-1 and UI-1): a thousand fish typed as the Turkish
page writes it is a thousand, a weight that reads two ways is refused in words with nothing stored, and "Plan harvest"
opens a form whose boxes save the very numbers its link carries, in every language and both looks."""
import uuid
from decimal import Decimal

from django.urls import reverse
from django.utils import translation

from core.models import Profile
from core.tests_typed_numbers import shown

from ..models import HandlingPlanItem, StockMovement
from .helpers import figures_right
from .test_harvest import HarvestTestCase


class TypedNumberPagesTests(HarvestTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def speak(self, language):
        Profile.objects.update_or_create(user=self.user, defaults={'language': language})

    def record(self, kind, **fields):
        return figures_right(self.client, reverse(f'farm:stock_{kind}', args=[self.t1.pk]), {
            'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(1).isoformat(), 'notes': '', **fields})

    def test_a_thousand_typed_as_the_page_writes_it_is_a_thousand(self):
        for language, typed in (('tr', '1.000'), ('nb', '1 000'), ('nb', '1\u00a0000'), ('en', '1,000')):
            with self.subTest(language=language, typed=typed):
                self.speak(language)
                self.assertEqual(self.record('mortality', count=typed, cause='oxygen', measured_weight_kg='').status_code, 302)
                self.assertEqual(StockMovement.objects.latest('id').count_delta, -1000)

    def test_what_reads_two_ways_or_another_way_is_refused_and_nothing_is_stored(self):
        before = StockMovement.objects.count()
        for language, kind, fields, named, words in (
                ('tr', 'mortality', {'count': '1,000', 'cause': 'oxygen'}, 'count', ('1000', '1.000')),
                ('en', 'mortality', {'count': '1.000', 'cause': 'oxygen'}, 'count', ('1000', '1,000')),
                ('tr', 'mortality', {'count': '1', 'cause': 'oxygen', 'measured_weight_kg': '4.200'}, 'measured_weight_kg',
                 ('4200', '4,2')),
                ('tr', 'weighing', {'avg_weight_g': '4.200'}, 'avg_weight_g', ('4200', '4,2')),
                ('nb', 'weighing', {'avg_weight_g': '4.200'}, 'avg_weight_g', ('4200', '4,2')),
                ('en', 'weighing', {'avg_weight_g': '4,200'}, 'avg_weight_g', ('4200', '4.2'))):
            with self.subTest(language=language, fields=fields):
                self.speak(language)
                response = self.record(kind, **fields)
                self.assertEqual(response.status_code, 422)
                [error] = response.context['form'].errors[named]
                for word in words:
                    self.assertIn(word, error)
                self.assertEqual(response.context['form'][named].value(), fields[named])      # as it was typed
        self.assertEqual(StockMovement.objects.count(), before)
        self.speak('tr')
        self.assertEqual(self.record('weighing', avg_weight_g='4,200').status_code, 302)       # the language's own comma
        self.assertEqual(StockMovement.objects.latest('id').avg_weight_g, Decimal('4.2'))

    def test_plan_harvest_opens_a_form_that_saves_the_numbers_its_link_carries(self):
        link = {'kind': 'harvest', 'unit': self.t1.pk, 'batch': self.batch.pk, 'planned_count': '1200',
                'planned_kg': '225.000', 'date': self.day(-5).isoformat()}
        for language in ('en', 'nb', 'tr'):
            self.speak(language)
            form = self.client.get(reverse('farm:handlingplanitem_create'), link).context['form']
            for look in ('classic', 'next'):
                with self.subTest(language=language, look=look):
                    with translation.override(language):                 # drawn as the page draws them
                        boxes = {name: shown(form[name])[look] for name in ('planned_count', 'planned_kg', 'date')}
                    self.assertEqual(boxes['date'], f'{self.day(-5):%d.%m.%Y}')
                    response = self.client.post(reverse('farm:handlingplanitem_create'), {
                        'kind': 'harvest', 'unit': str(self.t1.pk), 'batch': str(self.batch.pk),
                        'facility': str(self.facility.pk), **boxes})
                    self.assertEqual(response.status_code, 302)
                    plan = HandlingPlanItem.objects.get()
                    self.assertEqual((plan.planned_count, plan.planned_kg, plan.date),
                                     (1200, Decimal('225.000'), self.day(-5)))
                    HandlingPlanItem.objects.all().delete()
