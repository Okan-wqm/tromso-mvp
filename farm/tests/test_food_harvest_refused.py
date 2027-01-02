"""11-G4 (HIGH, food safety; REVIEW-11-12a Q1, the coordinator's call of 2026-12-12): a harvest for human consumption inside
a medicine withdrawal went ahead on one tick. Now it is refused, whatever is ticked: only a harvest whose fish are
destroyed or sent to ensilage goes ahead, asked, ticked, stored and logged as critical, as every harvest inside a
withdrawal was before. T-01 holds 2,000 fish of 125 g (HealthTestCase); a bath five days ago with a medicine of a 7-day
withdrawal holds them until 3 days ahead."""
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.urls import reverse

from core.models import AuditLog
from core.testing import rewriting

from ..handling import check, withdrawal as registry
from ..models import HandlingAcknowledgement, HarvestRecord, StockOperation
from ..stock import services as stock_services
from ..stock.dates import shown_date
from .helpers import figures_right, logged, make_facility, may_record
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
                self.assertIn('Not suitable for harvest', logged(log, 'Handling warnings acknowledged'))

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
                'measured_weight_kg': '62', 'facility': str(self.facility.pk), 'transport': '', 'vessel': '',
                'notes': '', 'handling_ack': seen, 'purpose': 'food'}
        refused = self.client.post(url, data, headers={'X-Modal': '1'})
        self.assertEqual(refused.status_code, 422)
        self.assertIn('These fish cannot be harvested for food', str(refused.context['form'].errors['purpose']))
        saved = figures_right(self.client, url, {**data, 'token': str(uuid.uuid4()), 'purpose': 'ensilage',
                                                 'loss_reason': 'sick'}, headers={'X-Modal': '1'})
        self.assertIn(saved.status_code, (204, 302))
        record = HarvestRecord.objects.get()
        self.assertEqual(record.purpose, 'ensilage')
        may_record(self.user, 'view_harvestrecord')
        listed = self.client.get(reverse('farm:harvests'), {'ui': 'classic'})
        self.assertContains(listed, 'Ensilage, not for food')


class NoProviderTests(HealthTestCase):
    """core-fixes-6a-2 B5 (REVIEW-1 of core-fixes-6a, L7): with no withdrawal provider registered (the health records not
    in), the harvest dialog said "Medicine withdrawal not checked" and a harvest for food went ahead: it failed open on
    the configuration. Now food is refused when the withdrawal was not checked; a harvest not for food goes ahead."""

    def test_food_is_refused_when_the_withdrawal_was_not_checked(self):
        facility = make_facility()
        with mock.patch.object(registry, '_providers', []):
            assessment = check.assess('harvest', self.t1, self.today, self.batch, operation='harvest')
            self.assertIn('Medicine withdrawal not checked: the health records are not in yet.', assessment.notes)
            with self.assertRaises(ValidationError) as caught:
                stock_services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.today, count=10,
                                              measured_weight_kg=Decimal(12), facility=facility,
                                              handling_ack=assessment.fingerprint)
            [said] = caught.exception.message_dict['purpose']
            self.assertIn('the medicine withdrawal was not checked', said)
            self.assertFalse(StockOperation.objects.filter(kind='harvest').exists())
            operation = stock_services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.today,
                                                      count=10, measured_weight_kg=Decimal(12), facility=facility,
                                                      handling_ack=assessment.fingerprint, purpose='destruction')
        self.assertEqual(HarvestRecord.objects.get(operation=operation).purpose, 'destruction')


class BackdatedFoodHarvestTests(HealthTestCase):
    """core-fixes-6a-2 B6 (REVIEW-1 of core-fixes-6a, L7): T-02's fish are bathed today with a medicine of a 7-day
    withdrawal, so a harvest of them for food today is refused. Entered again dated yesterday, before the course, no
    block held them that day, so it was saved with no question and a normal log line. Now a harvest dated before today
    of fish held today is asked ("Held today …"), and going on is stored and logged as critical; a harvest of fish not
    held today is not asked."""

    def setUp(self):
        super().setUp()
        self.facility = make_facility()
        self.fish = self.stock(unit=self.t2)
        self.treat(self.medicine(days=7), 0, 0, units=[self.t2])
        self.yesterday = self.today - timedelta(days=1)

    def harvest(self, day, **fields):
        return stock_services.record_harvest(self.user, unit=self.t2, batch=self.fish, day=day, count=10,
                                             measured_weight_kg=Decimal(12), facility=self.facility, **fields)

    def test_refused_for_food_today_and_asked_dated_before_it(self):
        seen = check.assess('harvest', self.t2, self.today, self.fish, operation='harvest').fingerprint
        with self.assertRaises(ValidationError) as caught:
            self.harvest(self.today, handling_ack=seen)
        self.assertIn('purpose', caught.exception.message_dict)
        with self.assertRaises(ValidationError) as caught:
            self.harvest(self.yesterday)                                   # no tick: asked
        self.assertIn('handling_ack', caught.exception.message_dict)
        assessment = check.assess('harvest', self.t2, self.yesterday, self.fish, operation='harvest')
        said = ' '.join(assessment.messages())
        self.assertIn(f'Held today by a medicine withdrawal of {self.fish.code}', said)
        operation = self.harvest(self.yesterday, handling_ack=assessment.fingerprint)
        self.assertEqual(HarvestRecord.objects.get(operation=operation).purpose, 'food')       # asked, not refused
        log = AuditLog.objects.get(entity_id=str(operation.pk), action=AuditLog.Action.CREATE)
        self.assertEqual(log.severity, AuditLog.Severity.CRITICAL)
        self.assertIn('Held today by a medicine withdrawal', logged(log, 'Handling warnings acknowledged'))
        self.assertTrue(HandlingAcknowledgement.objects.filter(operation=operation, warning='withdrawal').exists())
        # the acknowledgement of a withdrawal of today on a harvest dated before it is a handling's: the stock check and
        # check_withdrawal find nothing wrong (the harvest lies inside no withdrawal)
        from django.core.management import call_command
        from io import StringIO
        from ..stock import integrity
        self.assertEqual(integrity.problems(), [])
        call_command('check_withdrawal', stdout=StringIO())

    def test_its_row_says_dated_before_it_and_never_unfit(self):
        """The law review's L2 of 02.01.2027: the lists said "Not suitable for harvest" of a harvest dated before the bath."""
        seen = check.assess('harvest', self.t2, self.yesterday, self.fish, operation='harvest').fingerprint
        operation = self.harvest(self.yesterday, handling_ack=seen)
        row = HandlingAcknowledgement.objects.get(operation=operation, warning='withdrawal')
        self.assertTrue(row.dated_before)
        may_record(self.user, 'view_harvestrecord')
        self.client.force_login(self.user)
        for kept in (True, False):                          # False: a row written before it was kept, by the course's first day
            with rewriting(HandlingAcknowledgement):
                HandlingAcknowledgement.objects.filter(pk=row.pk).update(dated_before=kept)
            for address in ('farm:harvests', 'farm:stock_records', 'farm:warnings_gone_past'):
                with self.subTest(kept=kept, address=address):
                    page = self.client.get(reverse(address), {'ui': 'classic'})
                    self.assertContains(page, f'Held by a medicine withdrawal of {self.fish.code} on the day it was recorded')
                    self.assertNotContains(page, 'Not suitable for harvest')

    def test_fish_not_held_today_are_not_asked(self):
        from .test_stock import make_unit
        unit = make_unit('T-03', self.hall)
        free = self.stock(unit=unit)
        operation = stock_services.record_harvest(self.user, unit=unit, batch=free, day=self.yesterday, count=10,
                                                  measured_weight_kg=Decimal(12), facility=self.facility,
                                                  handling_ack=check.assess('harvest', unit, self.yesterday,
                                                                            free).fingerprint)
        log = AuditLog.objects.get(entity_id=str(operation.pk), action=AuditLog.Action.CREATE)
        self.assertNotIn('Held today', str(log.changes))
