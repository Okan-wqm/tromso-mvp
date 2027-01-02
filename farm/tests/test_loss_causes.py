"""LAW-1 step 1: the causes a person records on the day, so that every loss from 1 January 2027 can be given the
authority's category (Mattilsynet, "Nye krav til rapportering av tap i oppdrett fra januar 2027", reviewed 09.11.2026).
A cause not asked for on the day cannot be recovered later. Every case the official text names has a cause here, no old
cause is gone or renamed, and a harvest whose fish were destroyed or ensiled says why."""
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import AuditLog
from core.testing import rewriting
from farm import withdrawal_gate

from ..models import HarvestRecord, StockMovement
from ..models.harvest import SLAUGHTER_REJECT, HarvestLossReason
from ..models.stock import CLEANER_CULL_REASONS, PRODUCTION_CULL_REASONS, CullReason, MortalityCause
from ..stock import services
from .helpers import make_facility, may_record
from .test_stock import StockTestCase

# What both lists held before LAW-1, with the names people know them by: a recorded row keeps its value and its name.
OLD_MORTALITY = {
    'disease': 'Disease', 'water_quality': 'Water quality', 'oxygen': 'Low oxygen', 'temperature': 'Temperature',
    'ammonia': 'Ammonia', 'stress': 'Stress', 'handling': 'Handling', 'predation': 'Predation',
    'cannibalism': 'Cannibalism', 'starvation': 'Starvation', 'genetic': 'Genetic', 'treatment': 'Treatment',
    'unknown': 'Unknown', 'other': 'Other'}
OLD_CULL = {
    'small_size': 'Small size', 'deformed': 'Deformed', 'sick': 'Sick', 'poor_growth': 'Poor growth',
    'grading': 'Grading', 'quality': 'Quality', 'other': 'Other', 'injured': 'Injured', 'emaciated': 'Emaciated',
    'salmon_handling': 'Healthy, before the salmon are handled',
    'poor_environment': 'Healthy, before a poor environment', 'not_used': 'Healthy, no longer to be used'}


class CausesOnTheDayTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(count=100000, weight='10')            # enough that eight small losses of a day are no rise (raised.py)
        self.client.force_login(self.user)

    def posted(self, name, **data):
        return self.client.post(reverse(f'farm:stock_{name}', args=[self.t1.pk]), {
            'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(1).isoformat(), 'count': '5',
            'notes': '', **data}, headers={'X-Modal': '1'})

    def test_no_old_cause_is_gone_or_renamed(self):
        self.assertEqual({value: str(MortalityCause(value).label) for value in OLD_MORTALITY}, OLD_MORTALITY)
        self.assertEqual({value: str(CullReason(value).label) for value in OLD_CULL}, OLD_CULL)
        self.assertEqual([reason.value for reason in CLEANER_CULL_REASONS],       # Mattilsynet's six, as before
                         ['sick', 'injured', 'emaciated', 'salmon_handling', 'poor_environment', 'not_used'])

    def test_the_mortality_dialog_offers_and_stores_every_case_the_authority_names(self):
        named = ['infection', 'egg_fry', 'smoltification', 'failed_adaptation', 'injury', 'poisoning', 'deficiency', 'tumour']
        offered = [value for value, _label in self.client.get(
            reverse('farm:stock_mortality', args=[self.t1.pk])).context['form'].fields['cause'].choices]
        self.assertEqual([value for value in named if value not in offered], [])
        for cause in named:
            self.assertEqual(self.posted('mortality', cause=cause).status_code, 204, cause)
        self.assertEqual(sorted(StockMovement.objects.filter(kind='mortality').values_list('reason', flat=True)),
                         sorted(named))
        entry = AuditLog.objects.filter(entity_label__contains='Mortality').latest('created_at')
        self.assertIn('Tumour', entry.changes['Stock lines'][1])

    def test_the_cull_dialog_offers_and_stores_every_case_the_authority_names(self):
        named = ['infection', 'infection_control', 'sampling', 'injured', 'treatment_harm', 'environment',
                 'smoltification', 'failed_adaptation', 'deficiency', 'tumour']
        offered = [value for value, _label in self.client.get(
            reverse('farm:stock_cull', args=[self.t1.pk])).context['form'].fields['reason'].choices]
        self.assertEqual([value for value in named if value not in offered], [])
        for reason in named:
            self.assertEqual(self.posted('cull', reason=reason, method='blow_bled').status_code, 204, reason)
        self.assertEqual(sorted(StockMovement.objects.filter(kind='cull').values_list('reason', flat=True)),
                         sorted(named))

    @withdrawal_gate.opened('test fixture: a cause written straight in the database')
    def test_the_database_holds_both_lists(self):
        operation = services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.day(1), count=1,
                                         reason='sampling')
        for kind, reason in (('mortality', 'sampling'), ('cull', 'egg_fry'), ('cull', 'nonsense')):
            with self.assertRaises(IntegrityError), transaction.atomic():
                StockMovement.objects.create(operation=operation, batch=self.batch, unit=self.t1, kind=kind,
                                             count_delta=-1, reason=reason)


class NotForFoodTests(StockTestCase):
    """HRP-3, on the day: fish harvested and then destroyed or ensiled are a loss, so the harvest says why."""

    def setUp(self):
        super().setUp()
        self.batch = self.stock(count=1000)
        self.facility = make_facility()
        self.client.force_login(self.user)

    def harvest(self, **fields):
        return services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.day(1), count=10,
                                       measured_weight_kg=Decimal(1), facility=self.facility,
                                       **{'handling_ack': self.seen_now(), **fields})

    def seen_now(self):
        from ..handling import check
        return check.assess('harvest', self.t1, self.day(1), self.batch, operation='harvest').fingerprint

    def posted(self, **data):
        return self.client.post(reverse('farm:stock_harvest', args=[self.t1.pk]), {
            'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(1).isoformat(), 'count': '10',
            'measured_weight_kg': '1', 'facility': str(self.facility.pk), 'notes': '',
            'handling_ack': self.seen_now(), **data}, headers={'X-Modal': '1'})

    def test_the_reasons_are_the_slaughterhouses_and_a_production_fishs_culls(self):
        self.assertEqual(set(HarvestLossReason.values), {SLAUGHTER_REJECT, *(reason.value for reason in
                                                                            PRODUCTION_CULL_REASONS)})

    def test_the_dialog_asks_why_and_keeps_the_answer(self):
        refused = self.posted(purpose='destruction')
        self.assertEqual(refused.status_code, 422)
        self.assertIn('loss_reason', refused.context['form'].errors)
        self.assertFalse(HarvestRecord.objects.exists())
        self.assertEqual(self.posted(purpose='destruction', loss_reason='sick').status_code, 204)
        record = HarvestRecord.objects.get()
        self.assertEqual((record.purpose, record.loss_reason), ('destruction', 'sick'))
        entry = AuditLog.objects.get(entity_id=str(record.pk))
        self.assertEqual(entry.changes['Why they do not go to food'], [None, {'msgid': 'Sick'}])
        may_record(self.user, 'view_harvestrecord')
        said = self.client.get(reverse('farm:harvests')).content.decode()
        self.assertIn('Destroyed, not for food', said)
        self.assertIn('Sick', said)
        self.assertIn('Sick', self.client.get(reverse('farm:harvests') + '?ui=next').content.decode())

    def test_fish_for_food_have_no_reason(self):
        refused = self.posted(purpose='food', loss_reason='sick')
        self.assertEqual(refused.status_code, 422)
        self.assertIn('loss_reason', refused.context['form'].errors)
        with self.assertRaises(ValidationError) as caught:
            self.harvest(loss_reason='sick')
        self.assertIn('loss_reason', caught.exception.message_dict)
        self.assertEqual(self.posted(purpose='food').status_code, 204)
        self.assertEqual(HarvestRecord.objects.get().loss_reason, '')

    def test_other_says_what_it_was(self):
        with self.assertRaises(ValidationError) as caught:
            self.harvest(purpose='ensilage', loss_reason='other')
        self.assertIn('notes', caught.exception.message_dict)
        self.harvest(purpose='ensilage', loss_reason='other', notes='The ice ran out')

    def test_the_database_holds_the_rule(self):
        self.harvest(purpose='destruction', loss_reason='slaughter_reject')
        with rewriting(HarvestRecord):
            for fields in ({'purpose': 'food'}, {'loss_reason': 'nonsense'}):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    HarvestRecord.objects.update(**fields)
