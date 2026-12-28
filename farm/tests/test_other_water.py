"""Fish put into water their species is not marked for are asked about (the cross check's XCK-3): the three ticks of Species
(fresh, brackish, sea) were a label on a list, and a freshwater species went into a saltwater unit without a word. Asked at
a stocking, an opening balance, a transfer and a grading, never refused; the tick is stored, checked, logged as critical and
shown in the drawer and on Stock records."""
import uuid
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import AuditLog

from .. import withdrawal_gate
from ..models import StockOperation
from ..stock import services
from .test_stock import StockTestCase, make_unit

MODAL = {'X-Modal': '1'}
LABEL = 'Water the species is not marked for, accepted'


class OtherWaterTests(StockTestCase):
    def setUp(self):
        super().setUp()                     # the trout is marked for fresh water only, the salmon for fresh and sea water
        self.salt = make_unit('S-01', self.hall, water_type='saltwater')
        self.trouts = self.stock(count=1000, weight='100', days_ago=10, species=self.trout)

    def asked(self, call, *args, **kwargs):
        """The question, then the operation written once it is ticked."""
        before = StockOperation.objects.count()
        said = self.refused(call, *args, **kwargs)
        self.assertEqual((list(said), StockOperation.objects.count()), (['water_type_ack'], before))
        call(*args, **kwargs, water_type_ack=True)
        operation = StockOperation.objects.latest('created_at')
        self.assertTrue(operation.water_type_ack)
        entry = AuditLog.objects.filter(entity_type='stock operation', action='create').latest('created_at')
        self.assertEqual((entry.changes[LABEL], entry.severity), ([None, {'msgid': 'Yes'}], 'critical'))
        return said['water_type_ack']

    def test_a_stocking_into_other_water_is_asked_about_stored_and_logged(self):
        said = self.asked(self.stock, unit=self.salt, count=50, days_ago=2, species=self.trout)
        self.assertEqual(said, ['The water of S-01 is “Saltwater”, and Rainbow trout (RBT) is not marked for it (Species: '
                                'Fresh water). Check the unit and the fish, or tick the box below to go on.'])

    def test_a_transfer_and_a_grading_and_an_opening_balance_too(self):
        self.asked(services.record_transfer, self.user, source=self.t1, batch=self.trouts, day=self.day(4),
                   legs=[(self.salt, 100), (self.t2, 50)], reason='density')
        self.asked(services.record_grading, self.user, source=self.t1, batch=self.trouts, day=self.day(3),
                   outputs=[(self.salt, 100, Decimal(120), 'Large')], remainder_avg_weight_g=Decimal(95))
        self.user.user_permissions.add(Permission.objects.get(codename='change_platformsettings'))
        other = make_unit('S-02', self.hall, water_type='brackish')
        self.asked(services.record_opening_balance, self.user, species=self.trout, input_stage='smolt',
                   origin='own_hatchery', stocked_on=self.day(200), day=self.day(2), year_class=2026, document='Count sheet',
                   lines=[(other, 100, Decimal(300))])

    def test_a_species_marked_for_both_and_a_recount_and_a_void_are_not_asked(self):
        self.stock(unit=make_unit('S-03', self.hall, water_type='saltwater'), count=50, days_ago=2)       # smolt go to sea
        self.stock(unit=make_unit('S-04', self.hall, water_type='brackish'), count=60, days_ago=2)        # and grow in between
        self.stock(unit=self.salt, count=50, days_ago=3, species=self.trout, water_type_ack=True)
        there = self.salt.movements.latest('id').batch
        services.record_count_correction(self.user, unit=self.salt, batch=there, day=self.day(2), count_delta=1,
                                         reason='counted again')
        dead = self.mortality(there, 5, days_ago=2, unit=self.salt)
        services.void(self.user, dead, 'typed twice')
        self.assertEqual(list(StockOperation.all_objects.filter(water_type_ack=True).values_list('kind', flat=True)),
                         ['input'])

    def test_a_tick_that_was_not_needed_is_not_stored(self):
        self.stock(unit=self.t2, count=50, days_ago=2, water_type_ack=True)
        self.assertFalse(StockOperation.objects.latest('created_at').water_type_ack)

    @withdrawal_gate.opened('test fixture: a stock operation written straight in the database')
    def test_the_database_keeps_it_to_the_operations_that_put_fish_into_water(self):
        with self.assertRaisesMessage(IntegrityError, 'chk_stock_operations_water_type_ack_on_placing'), \
                transaction.atomic():
            StockOperation.objects.create(kind='mortality', date=self.today, water_type_ack=True)

    def test_the_dialog_asks_with_its_box_and_the_drawer_and_the_list_say_it(self):
        url = reverse('farm:stock_transfer', args=[self.t1.pk])
        data = {'token': str(uuid.uuid4()), 'batch': str(self.trouts.pk), 'date': self.day(1).isoformat(), 'reason': 'density',
                'rows-TOTAL_FORMS': 1, 'rows-INITIAL_FORMS': 0, 'rows-0-unit': str(self.salt.pk), 'rows-0-count': '100'}
        answer = self.client.post(url, data, headers=MODAL)
        self.assertContains(answer, 'is not marked for it', status_code=422)
        self.assertContains(answer, 'Put the fish in this water', status_code=422)
        self.assertEqual(self.client.post(url, {**data, 'water_type_ack': 'on'}, headers=MODAL).status_code, 204)
        for look in ('classic', 'next'):
            for page in (reverse('farm:production_units') + f'?unit={self.salt.pk}&ui={look}',
                         reverse('farm:stock_records') + f'?ui={look}'):
                self.assertContains(self.client.get(page), LABEL)
