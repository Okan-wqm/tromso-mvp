"""One name for a stock operation wherever it is said (audit STK-11): the void's question called an escape and a recount
"count adjustment" and an opening balance "stocking", though the drawer listed the last by its name and the activity log
all three. Two of them on one day could not be told apart by the question that takes one out of the book."""
from decimal import Decimal

from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils.translation import override

from ..stock import services
from .test_stock import StockTestCase

MODAL = {'X-Modal': '1'}


class OperationNameTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(count=1000, weight='100', days_ago=10)
        who = {'unit': self.t1, 'batch': self.batch, 'day': self.day(2)}
        opening = {'document': 'Count sheet'}
        self.named = {
            'Escape': services.record_escape(self.user, **who, count=5, cause='A hole'),
            'Count correction': services.record_count_correction(self.user, **who, count_delta=-5, reason='Counted'),
            'Opening balance': services._input(self.user, species=self.salmon, input_stage='smolt', origin='own_hatchery',
                                               day=self.day(2), lines=[(self.t2, 10, Decimal(50))], year_class=2025,
                                               stocked_on=self.day(200), opening=opening),
            'Mortality': self.mortality(self.batch, 1, days_ago=2)}

    def test_the_list_the_question_the_message_and_the_log_say_the_same(self):
        for name, operation in self.named.items():
            with self.subTest(name=name):
                unit = operation.movements.get().unit
                drawer = self.client.get(reverse('farm:production_units'), {'unit': unit.pk, 'ui': 'classic'})
                self.assertContains(drawer, f'<strong>{name}</strong>')
                self.assertTrue(services.label(operation).startswith(f'{name} · '))
                self.assertTrue(str(operation).startswith(name))
                url = reverse('farm:stock_void', args=[operation.pk])
                day = services.shown_date(operation.date)
                self.assertContains(self.client.get(url, headers=MODAL), f'Void the {name.lower()} of {day}?')
                answer = self.client.post(url, {'reason': 'typed on the wrong day'}, headers=MODAL)
                self.assertEqual(answer.status_code, 204)
                self.assertEqual([str(message) for message in get_messages(answer.wsgi_request)][-1],
                                 f'{name} of {day} voided.')

    def test_the_log_stays_in_english_whatever_the_language_of_the_person(self):
        with override('tr'):
            self.assertTrue(services.label(self.named['Escape']).startswith('Escape · '))
