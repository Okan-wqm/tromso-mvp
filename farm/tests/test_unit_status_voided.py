"""A void puts a unit's status back as the operation found it (audit STK-7). The void of the harvest that emptied a unit
in quarantine made it "active", its quarantine and its reason gone unsaid; the void of a stocking into the wrong tank left
it "fallow" though it was being prepared. The status each operation moves a unit from is kept on its line."""
from decimal import Decimal

from core.audit import message
from core.models import AuditLog
from core.testing import rewriting
from farm import withdrawal_gate

from ..models import StockMovement, Tank
from ..models.tank import Status
from ..stock import services
from .helpers import make_facility
from .test_stock import StockTestCase

D = Decimal


class StatusPutBackTests(StockTestCase):
    def set_status(self, status, reason='', unit=None):
        unit = Tank.objects.get(pk=(unit or self.t1).pk)
        unit.status = status
        unit.save()
        unit.status_reason = reason
        unit.save()

    def status(self, unit=None):
        unit = Tank.objects.get(pk=(unit or self.t1).pk)
        return unit.status, unit.status_reason

    def harvest(self, batch, count=2000, **fields):
        return services.record_harvest(self.user, unit=self.t1, batch=batch, day=self.day(1), count=count,
                                       measured_weight_kg=D(250), facility=make_facility(), **fields)

    def test_fish_that_come_back_find_the_quarantine_and_its_reason(self):
        batch = self.stock()
        self.set_status(Status.QUARANTINE, 'Waiting for the vet’s answer')
        harvest = self.harvest(batch)
        self.assertEqual(self.status(), ('cleaning', ''))
        services.void(self.user, harvest, 'the wrong unit')
        self.assertEqual(self.status(), ('quarantine', 'Waiting for the vet’s answer'))
        self.assertStockAddsUp()

    def test_a_unit_being_harvested_is_being_harvested_again(self):
        batch = self.stock()
        self.set_status(Status.HARVESTING)
        services.void(self.user, self.harvest(batch), 'the wrong kilos')
        self.assertEqual(self.status(), ('harvesting', ''))

    def test_so_whichever_removal_is_voided(self):
        batch = self.stock()
        dead = self.mortality(batch, 10, days_ago=3)
        self.set_status(Status.QUARANTINE, 'IPN suspected')
        self.harvest(batch, 1990)
        services.void(self.user, dead, 'the wrong unit')        # the harvest did not say it emptied the unit
        self.assertEqual(self.status(), ('quarantine', 'IPN suspected'))

    def test_a_unit_stocked_by_mistake_is_what_it_was_before(self):
        for status in (Status.PREPARING, Status.FALLOW):
            with self.subTest(status=status):
                self.set_status(status, 'New lining')
                batch = self.stock()
                self.assertEqual(self.status(), ('active', ''))
                services.void(self.user, batch.movements.get().operation, 'the wrong tank')
                self.assertEqual(self.status(), (status, 'New lining'))

    def test_a_move_puts_both_its_units_back(self):
        batch = self.stock()
        self.set_status(Status.QUARANTINE, 'IPN suspected')
        self.set_status(Status.PREPARING, unit=self.t2)
        moved = services.record_transfer(self.user, source=self.t1, batch=batch, day=self.day(1), legs=[(self.t2, 2000)],
                                         reason='density')
        self.assertEqual((self.status()[0], self.status(self.t2)[0]), ('cleaning', 'active'))
        services.void(self.user, moved, 'the wrong batch')
        self.assertEqual((self.status(), self.status(self.t2)), (('quarantine', 'IPN suspected'), ('preparing', '')))

    def test_what_a_person_said_since_stays_where_it_can(self):
        batch = self.stock()
        harvest = self.harvest(batch)
        self.set_status(Status.MAINTENANCE, 'The drain')
        services.void(self.user, harvest, 'the wrong unit')
        self.assertEqual(self.status(), ('maintenance', 'The drain'))
        self.set_status(Status.PREPARING, unit=self.t2)
        other = self.stock(self.t2)
        self.set_status(Status.HARVESTING, unit=self.t2)
        services.void(self.user, other.movements.get().operation, 'the wrong tank')
        self.assertEqual(self.status(self.t2), ('cleaning', ''))

    def test_a_record_older_than_the_rule_does_what_it_did(self):
        batch = self.stock()
        self.set_status(Status.QUARANTINE, 'IPN suspected')
        harvest = self.harvest(batch)
        with withdrawal_gate.opened('test fixture: a row as an older version left it'):
            with rewriting(StockMovement):
                StockMovement.objects.update(status_before='', status_reason_before='')
        services.void(self.user, harvest, 'the wrong unit')
        self.assertEqual(self.status(), ('active', ''))

    def test_the_units_log_says_which_stock_operation_moved_it(self):
        """7-G8: the unit's log read as if the person had set the status."""
        batch = self.stock()
        harvest = self.harvest(batch)
        entries = AuditLog.objects.filter(entity_id=str(self.t1.pk), action='update').order_by('created_at')
        self.assertEqual(entries.last().changes, {'Status': [message('Active'), message('Fallow')],
                                                  'Stock operation': [None, services.label(harvest)]})
        services.void(self.user, harvest, 'the wrong unit')
        self.assertEqual(entries.last().changes, {'Status': [message('Fallow'), message('Active')],
                                                  'Voided stock operation': [None, services.label(harvest)]})
