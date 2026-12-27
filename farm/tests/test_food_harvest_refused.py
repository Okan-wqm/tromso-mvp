"""11-G4 (HIGH, food safety; REVIEW-11-12a Q1, the coordinator's call of 2026-12-12): a harvest for human consumption inside
a medicine withdrawal went ahead on one tick. Now it is refused, whatever is ticked: only a harvest whose fish are
destroyed or sent to ensilage goes ahead, asked, ticked, stored and logged as critical, as every harvest inside a
withdrawal was before. T-01 holds 2,000 fish of 125 g (HealthTestCase); a bath five days ago with a medicine of a 7-day
withdrawal holds them until 3 days ahead."""
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from core.models import AuditLog

from ..handling import check
from ..models import HarvestRecord, StockOperation
from ..stock import services as stock_services
from ..stock.dates import shown_date
from .helpers import make_facility, may_record
from .test_health import HealthTestCase


class FoodHarvestRefusedTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.facility = make_facility()
        self.treat(self.medicine(days=7), 5, 5)                     # held until 3 days ahead
        self.held = (f'Not suitable for harvest — medicine withdrawal of {self.batch.code}: harvest from '
                     f'{shown_date(self.day(-3))}.')

    def harvest(self, **fields):
        seen = check.assess('harvest', self.t1, self.today, self.batch, operation='harvest').fingerprint
        return stock_services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.today, count=500,
                                             measured_weight_kg=Decimal(600), facility=self.facility,
                                             handling_ack=seen, **fields)

    def test_a_harvest_for_food_is_refused_whatever_is_ticked(self):
        with self.assertRaises(ValidationError) as caught:
            self.harvest()                                          # food, the default, with the box ticked
        [said] = caught.exception.message_dict['purpose']
        self.assertEqual(said, f'These fish cannot be harvested for food: {self.held} Choose "Destroyed" or '
                               f'"Ensilage" as where the fish go, or harvest them for food once the withdrawal has '
                               f'ended.')
        self.assertFalse(StockOperation.objects.filter(kind='harvest').exists())

    def test_a_harvest_not_for_food_goes_ahead_ticked_and_logged_critical(self):
        for purpose in ('destruction', 'ensilage'):
            with self.subTest(purpose=purpose):
                operation = self.harvest(purpose=purpose)
                self.assertEqual(HarvestRecord.objects.get(operation=operation).purpose, purpose)
                log = AuditLog.objects.get(entity_id=str(operation.pk), action=AuditLog.Action.CREATE)
                self.assertEqual(log.severity, AuditLog.Severity.CRITICAL)
                self.assertIn('Not suitable for harvest', log.changes['Handling warnings acknowledged'][1])

    def test_not_for_food_is_still_asked_first(self):
        with self.assertRaises(ValidationError) as caught:
            stock_services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.today, count=500,
                                          measured_weight_kg=Decimal(600), facility=self.facility,
                                          purpose='destruction')
        self.assertEqual(set(caught.exception.message_dict), {'handling_ack'})

    def test_an_unknown_end_refuses_food_too(self):
        held = self.medicine(name='Unknown end vet.')                # no withdrawal row: the end is unknown
        self.treat(held, 2, 2)
        with self.assertRaises(ValidationError) as caught:
            self.harvest()
        self.assertIn('end unknown', caught.exception.message_dict['purpose'][0])

    def test_without_a_withdrawal_a_harvest_for_food_goes_ahead(self):
        operation = stock_services.record_harvest(self.user, unit=self.t2, batch=self.stock(unit=self.t2),
                                                  day=self.today, count=10, measured_weight_kg=Decimal(12),
                                                  facility=self.facility,
                                                  handling_ack=check.assess('harvest', self.t2, self.today).fingerprint)
        self.assertEqual(HarvestRecord.objects.get(operation=operation).purpose, 'food')

    def test_the_dialog_asks_where_the_fish_go_and_refuses_food(self):
        url = reverse('farm:stock_harvest', args=[self.t1.pk])
        form = self.client.get(url).context['form']
        self.assertEqual(form.fields['purpose'].initial, 'food')
        seen = check.assess('harvest', self.t1, self.today, self.batch, operation='harvest').fingerprint
        data = {'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.today.isoformat(), 'count': '500',
                'measured_weight_kg': '600', 'facility': str(self.facility.pk), 'transport': '', 'vessel': '',
                'notes': '', 'handling_ack': seen, 'purpose': 'food'}
        refused = self.client.post(url, data, headers={'X-Modal': '1'})
        self.assertEqual(refused.status_code, 422)
        self.assertIn('These fish cannot be harvested for food', str(refused.context['form'].errors['purpose']))
        saved = self.client.post(url, {**data, 'token': str(uuid.uuid4()), 'purpose': 'ensilage',
                                       'loss_reason': 'sick'}, headers={'X-Modal': '1'})
        self.assertIn(saved.status_code, (204, 302))
        record = HarvestRecord.objects.get()
        self.assertEqual(record.purpose, 'ensilage')
        may_record(self.user, 'view_harvestrecord')
        listed = self.client.get(reverse('farm:harvests'), {'ui': 'classic'})
        self.assertContains(listed, 'Ensilage, not for food')
