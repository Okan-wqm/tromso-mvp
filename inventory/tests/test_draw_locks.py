"""A taking and its treatment's own writes take turns (plan/medicine-stock/SPEC.md v2, 4.6): every path locks the fish,
then the treatment, then the store's items and locations. The treatment's row is where a taking meets a void or a last
day: whichever comes second waits for the first and sees what it wrote. Two real transactions, each in its own
thread and connection; the first is held after it has locked the treatment."""
import threading
import time as clock
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection, connections
from django.test import TransactionTestCase

from farm.health import services as health_services
from farm import withdrawal_gate
from farm.models import Medicine, MedicineWithdrawal, ProductionDepartment, Site, Supplier
from farm.stock import services as stock_services
from farm.stock.dates import site_today
from farm.tests.helpers import PRESCRIBED, going_on, make_species
from farm.tests.test_stock import make_unit

from .. import services
from ..models import InventoryLot, StorageLocation

D = Decimal


class DrawLockTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.boss = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        site = Site.objects.create(name='Bergen', code='BG', timezone='UTC')
        self.t1 = make_unit('T-01', ProductionDepartment.objects.create(site=site, name='Hall A', code='HA'))
        self.today = site_today(site)
        stock_services.record_input(self.boss, species=make_species(), input_stage='fry', origin='own_hatchery',
                                    day=self.today - timedelta(days=10), lines=[(self.t1, 1000, D('80'))])
        medicine = Medicine.objects.create(name='Test Florfenicol', kind='antibacterial', administration='bath',
                                           active_substance='florfenicol')
        with withdrawal_gate.opened('test fixture: no withdrawal, so a void frees no fish and asks nothing'):
            MedicineWithdrawal.objects.create(medicine=medicine, species=None, days=0, safety_margin_pct=0, note='')
        self.cabinet = StorageLocation.objects.create(site=site, name='Medicine cabinet', code='MC-1',
                                                      kind='medicine_cabinet')
        services.receive(self.boss, supplier=Supplier.objects.create(name='Vet AS', code='VET', supplies=['medicines']),
                         day=self.today - timedelta(days=5),
                         lines=[(medicine, 'S1', self.today + timedelta(days=200), self.cabinet, D('2.5'), None, '')],
                         units={medicine: 'l'})
        self.lot = InventoryLot.objects.get(number='S1')
        self.treatment = going_on(health_services.record_treatment, self.boss, units=[self.t1], method='bath',
                                  reason='bacterial', start_date=self.today - timedelta(days=2),
                                  end_date=self.today - timedelta(days=1), medicine=medicine, medicine_source='store',
                                  **PRESCRIBED)

    def take(self):
        return services.draw_for_treatment(self.boss, treatment=self.treatment, location=self.cabinet, lot=self.lot,
                                           day=self.today - timedelta(days=1), quantity=D('0.4'))

    def void(self):
        return health_services.void_treatment(self.boss, self.treatment, 'Wrong unit')

    def turns(self, first, second, held_at):
        """Runs `first` in a thread until it reaches `held_at` (an object and the name of its function, patched), then
        `second` in another; {'first': its outcome, 'second': its outcome, 'waited': whether the second waited for a
        lock}."""
        owner, name = held_at
        original = getattr(owner, name)
        reached, go, done = threading.Event(), threading.Event(), {}

        def paused(*args, **kwargs):
            if threading.current_thread().name == 'first' and not reached.is_set():
                reached.set()
                go.wait(30)
            return original(*args, **kwargs)

        def run(label, job):
            try:
                done[label] = job()
            except Exception as error:      # noqa: BLE001 - the outcome is what the test is about
                done[label] = error
            finally:
                connections.close_all()

        with mock.patch.object(owner, name, paused):
            one = threading.Thread(target=run, args=('first', first), name='first')
            two = threading.Thread(target=run, args=('second', second), name='second')
            one.start()
            self.assertTrue(reached.wait(30), 'the first write never reached the point it is held at')
            two.start()
            done['waited'] = self.blocked(two)
            go.set()
            one.join(60)
            two.join(60)
        return done

    def blocked(self, thread, seconds=30):
        deadline = clock.monotonic() + seconds
        while clock.monotonic() < deadline:
            with connection.cursor() as cursor:
                cursor.execute('SELECT count(*) FROM pg_locks AS asked JOIN pg_stat_activity AS activity '
                               'ON activity.pid = asked.pid WHERE NOT asked.granted AND asked.pid <> pg_backend_pid() '
                               'AND activity.datname = current_database()')
                if cursor.fetchone()[0]:
                    return True
            if not thread.is_alive():
                return False
            clock.sleep(0.05)
        return False

    def test_a_taking_after_the_void_waits_and_finds_the_treatment_voided(self):
        from inventory.takings import TakingsProvider
        done = self.turns(self.void, self.take, (TakingsProvider, 'live_draw_days'))
        self.assertTrue(done['waited'])
        self.assertIsInstance(done['second'], ValidationError)
        self.assertEqual(done['second'].message_dict, {'__all__': ['This treatment is voided.']})

    def test_a_void_after_the_taking_waits_and_finds_the_taking(self):
        done = self.turns(self.take, self.void, (services, '_commit'))
        self.assertTrue(done['waited'])
        self.assertIsInstance(done['second'], ValidationError)
        self.assertIn('void that issue first', done['second'].messages[0])
