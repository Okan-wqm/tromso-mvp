"""What a tired person types wrong in a stock dialog (audit STK-6, STK-12): asked about or refused on its field, with what
was typed kept, never a server error and never a silent record. Every dialog of a unit's fish, a new batch and an opening
balance, posted through its page."""
import uuid
from decimal import Decimal

from django.db import connection
from django.urls import reverse

from ..forms.stock import MOST_FISH
from ..models import StockOperation
from .helpers import make_facility
from .test_stock import StockTestCase, make_unit

D = Decimal
MODAL = {'X-Modal': '1'}
TOO_MANY = '3000000000'


class TypedWrongCase(StockTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(count=1000, weight='100', days_ago=10)
        self.t3 = make_unit('T-03', self.hall)

    def data(self, **fields):
        return {'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(1).isoformat(), **fields}

    def rows(self, *rows):
        data = {'rows-TOTAL_FORMS': len(rows), 'rows-INITIAL_FORMS': 0, 'rows-MIN_NUM_FORMS': 1, 'rows-MAX_NUM_FORMS': 12}
        for index, row in enumerate(rows):
            data.update({f'rows-{index}-{name}': value for name, value in row.items()})
        return data

    def post(self, kind, **fields):
        return self.client.post(reverse(f'farm:stock_{kind}', args=[self.t1.pk]), self.data(**fields), headers=MODAL)

    def recorded(self):
        return StockOperation.objects.exclude(kind='input')


class OutOfTheColumnTests(TypedWrongCase):
    def test_the_bound_is_what_the_column_holds(self):
        self.assertEqual(MOST_FISH, connection.ops.integer_field_range('IntegerField')[1])

    def test_a_number_of_fish_no_column_holds_is_refused_on_its_field(self):
        """STK-6: each of these was a server error, and what was typed was lost."""
        leg = self.rows({'unit': self.t2.pk, 'count': TOO_MANY})
        graded = self.rows({'unit': self.t2.pk, 'count': TOO_MANY, 'avg_weight_g': '90'})
        cases = [('mortality', {'count': TOO_MANY, 'cause': 'disease'}, 'count'),
                 ('cull', {'count': TOO_MANY, 'reason': 'injured', 'method': 'blow_bled'}, 'count'),
                 ('escape', {'count': TOO_MANY, 'cause': 'A hole'}, 'count'),
                 ('delivery', {'count': TOO_MANY, 'destination': 'A farm'}, 'count'),
                 ('count', {'count': TOO_MANY, 'direction': 'more', 'reason': 'Counted'}, 'count'),
                 ('harvest', {'count': TOO_MANY, 'measured_weight_kg': '10', 'facility': make_facility().pk}, 'count'),
                 ('weighing', {'sample_count': TOO_MANY, 'sample_weight_kg': '1'}, 'sample_count'),
                 ('transfer', {'reason': 'density', **leg}, None), ('grading', graded, None)]
        for kind, fields, field in cases:
            with self.subTest(kind=kind):
                answer = self.post(kind, **fields)
                self.assertEqual(answer.status_code, 422)
                errors = answer.context['form'].errors[field] if field else answer.context['rows'].errors[0]['count']
                self.assertEqual(errors, [f'Ensure this value is less than or equal to {MOST_FISH}.'])
                self.assertContains(answer, TOO_MANY, status_code=422)                   # what was typed is still there
        self.assertFalse(self.recorded().exists())

    def test_a_new_batch_too(self):
        answer = self.client.post(reverse('farm:stock_input'), {
            'token': str(uuid.uuid4()), 'species': self.salmon.pk, 'input_stage': 'fry', 'origin': 'own_hatchery',
            'medicine_before': 'none',
            'input_date': self.day(1).isoformat(), 'count': TOO_MANY, 'avg_weight_g': '1', 'units-TOTAL_FORMS': 1,
            'units-INITIAL_FORMS': 0, 'units-MIN_NUM_FORMS': 1, 'units-MAX_NUM_FORMS': 20, 'units-0-unit': self.t2.pk,
            'units-0-count': TOO_MANY}, headers=MODAL)
        self.assertEqual(answer.status_code, 422)
        self.assertIn('count', answer.context['form'].errors)
        self.assertIn('count', answer.context['rows'].errors[0])

    def test_a_sample_whose_average_no_fish_has_says_so(self):
        for count, kilos, grams in (('1', '99999999', '99,999,999,000.0000'), ('10000', '0.0001', '0.0000')):
            answer = self.post('weighing', sample_count=count, sample_weight_kg=kilos)
            self.assertEqual(answer.status_code, 422)
            [said] = answer.context['form'].errors['sample_weight_kg']
            self.assertIn(f'make an average of {grams} g each: check the number of fish and their weight.', said)
        self.assertFalse(self.recorded().exists())


class WhatIsOverTests(StockTestCase):
    """Audit STK-13: 0.1 kg above a full unit was asked about as "5,000 kg, 100 % of its max biomass (5,000 kg)"."""

    def asked(self, count, weight):
        [said] = self.refused(self.stock, self.t2, count=count, weight=weight)['over_capacity_ack']
        return said

    def test_the_question_shows_what_is_over(self):
        self.assertIn('would hold 5,000.1 kg', self.asked(50001, '100'))
        self.assertIn(', 100.002 % of its max biomass (5,000 kg at', self.asked(50001, '100'))
        self.assertIn('would hold 5,000.001 kg', self.asked(5000001, '1'))
        self.assertIn('would hold 5,001 kg', self.asked(50010, '100'))
        self.stock(self.t2, count=50000, weight='100')              # exactly full: nothing asked
