"""One order for every lock a write takes on the farm's structure (cross review of the merge, finding 1): the fish first
(batches, then units), then the place going up (production departments, then sites). Two writes that both follow it wait
for each other and never deadlock. Checked with two real transactions on two connections."""
import threading
import time as clock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connections, transaction
from django.test import Client, SimpleTestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import softdelete
from ..models import Equipment, EquipmentSystem, EquipmentType, ProductionDepartment, Site, System, Tank
from .test_equipment import equipment_data, link
from .test_stock import make_unit
from core.testing import delete_confirmed


class LockOrderTests(TransactionTestCase):
    serialized_rollback = True      # the rows migrations write come back for later tests

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.site = Site.objects.create(name='Bergen', code='BG')
        self.hall = ProductionDepartment.objects.create(site=self.site, name='Hall B', code='HB')
        self.unit = make_unit('T-50', self.hall)

    def run_together(self, *jobs):
        results = []

        def run(name, job):
            try:
                job()
                results.append((name, 'ok'))
            except Exception as error:      # noqa: BLE001 - the outcome is what the test is about
                results.append((name, f'{type(error).__name__}: {str(error)[:100]}'))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=run, args=job) for job in jobs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        return sorted(results)

    def test_a_department_deleted_while_one_of_its_units_is_saved_waits_and_never_deadlocks(self):
        held = threading.Event()

        def save_the_unit():
            with transaction.atomic():
                unit = Tank.all_objects.select_for_update(of=('self',)).get(pk=self.unit.pk)   # as an edit locks it
                held.set()
                clock.sleep(1)                                     # the delete reaches its locks meanwhile
                unit.notes = 'edited'
                unit.save()                                        # its site and department locked by the save

        def delete_the_department():
            held.wait(10)
            client = Client(raise_request_exception=True)
            client.force_login(self.user)
            response = delete_confirmed(client, reverse('farm:productiondepartment_delete', args=[self.hall.pk]))
            assert response.status_code in (200, 302), response.status_code

        self.assertEqual(self.run_together(('save', save_the_unit), ('delete', delete_the_department)),
                         [('delete', 'ok'), ('save', 'ok')])
        self.assertTrue(ProductionDepartment.all_objects.get(pk=self.hall.pk).is_deleted)
        self.assertEqual(Tank.all_objects.get(pk=self.unit.pk).notes, 'edited')


class UnderAParentBeingDeletedTests(TransactionTestCase):
    """COR-5: a record made, moved or brought back under a parent whose delete is under way waits for it and is refused; it
    stayed live under the deleted parent, where no page shows it. Two connections: the delete holds its locks until the
    other write waits for them (or, were it not to wait, is done)."""

    serialized_rollback = True

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.site = Site.objects.create(name='Bergen', code='BG')
        self.client.force_login(self.user)

    def while_deleted(self, record, write):
        """What `write()` answers while `record` is being deleted on another connection."""
        locked, written, failed = threading.Event(), threading.Event(), []

        def delete():
            try:
                with transaction.atomic():
                    row = type(record).objects.select_for_update().get(pk=record.pk)
                    softdelete.execute(softdelete.plan_delete(row), self.user)
                    locked.set()
                    for _tick in range(1800):
                        if written.wait(0.1) or self.someone_waits():
                            break
            except Exception as error:      # noqa: BLE001 - said by the assertion below
                failed.append(error)
                locked.set()
            finally:
                connections.close_all()
        thread = threading.Thread(target=delete)
        thread.start()
        self.assertTrue(locked.wait(180), 'the delete had its locks')         # else the write below comes first
        try:
            return write()
        finally:
            written.set()
            thread.join(180)
            self.assertEqual(failed, [])
            self.assertTrue(type(record).all_objects.get(pk=record.pk).is_deleted)

    @staticmethod
    def someone_waits():
        with connections['default'].cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")
            return cursor.fetchone() is not None

    def test_a_department_made_in_a_site_being_deleted_is_refused_on_its_site(self):
        page = self.while_deleted(self.site, lambda: self.client.post(
            reverse('farm:productiondepartment_create'), {'name': 'Hall A', 'code': 'HA', 'site': str(self.site.pk),
                                                          'type': 'grow_out', 'status': 'active'}))
        self.assertEqual(page.status_code, 422, page.get('Location'))
        self.assertEqual(page.context['form'].errors['site'], ['Site “Bergen (BG)” is deleted.'])
        self.assertFalse(ProductionDepartment.objects.filter(code='HA').exists())

    def test_equipment_moved_to_a_department_being_deleted_is_refused(self):
        """An edit locks the parents it changes (a department itself never changes its site)."""
        here, there = (ProductionDepartment.objects.create(site=self.site, name=name, code=code)
                       for name, code in (('Hall A', 'HA'), ('Hall B', 'HB')))
        kind, ras = EquipmentType.objects.get(code='pump-centrifugal'), System.objects.create(site=self.site, name='RAS', code='R1')
        pump = Equipment.objects.create(production_department=here, name='Main pump', code='P-1', equipment_type=kind,
                                        specifications={'flowRate': 100})
        EquipmentSystem.objects.create(equipment=pump, system=ras, is_primary=True)
        url = reverse('farm:equipment_edit', args=[pump.pk])
        version = {'version': str(pump.version)}

        def moved(hall):
            return self.client.post(url, equipment_data(kind, hall, [link(ras, primary=True)], {'flowRate': '100'}, code='P-1',
                                                        **version))
        page = self.while_deleted(there, lambda: moved(there))
        self.assertEqual(page.status_code, 422, page.get('Location'))
        self.assertEqual(page.context['form'].errors['production_department'],
                         ['Production department “Hall B (HB)” is deleted.'])
        pump.refresh_from_db()
        self.assertEqual(pump.production_department, here)
        third = ProductionDepartment.objects.create(site=self.site, name='Hall C', code='HC')
        self.assertEqual(moved(third).status_code, 302)                       # what was refused is the deleted one alone
        pump.refresh_from_db()
        self.assertEqual(pump.production_department, third)

    def test_a_department_brought_back_into_a_site_being_deleted_is_refused(self):
        hall = ProductionDepartment.objects.create(site=self.site, name='Hall B', code='HB')
        with transaction.atomic():
            softdelete.execute(softdelete.plan_delete(hall), self.user)

        def restore():
            with self.assertRaisesMessage(ValidationError, 'Site “Bergen (BG)” is deleted.'):
                softdelete.restore(ProductionDepartment.all_objects.get(pk=hall.pk), self.user)
        self.while_deleted(self.site, restore)
        self.assertTrue(ProductionDepartment.all_objects.get(pk=hall.pk).is_deleted)

    def test_an_edit_that_keeps_its_links_locks_no_parent(self):
        """Every save of every tab would otherwise queue behind any other write of its site."""
        hall = ProductionDepartment.objects.create(site=self.site, name='Hall B', code='HB')
        with transaction.atomic(), CaptureQueriesContext(connections['default']) as ran:
            softdelete.lock_parents(hall, before=ProductionDepartment.objects.get(pk=hall.pk))
        self.assertFalse([query for query in ran.captured_queries if 'FOR NO KEY UPDATE' in query['sql']])


class CrossedWritesTests(TransactionTestCase):
    """The backstop: a write the database aborted for another one at the same moment (a deadlock, a serialization
    failure) says "try again" and saves nothing, never a server error."""

    serialized_rollback = True

    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.site = Site.objects.create(name='Bergen', code='BG')

    def test_a_write_the_database_aborted_for_another_says_try_again(self):
        from unittest import mock

        import psycopg
        from django.db import OperationalError

        from core.crud import UpdateView
        from .helpers import site_data
        client = Client()
        client.force_login(self.user)
        url = reverse('farm:site_edit', args=[self.site.pk])
        for cause in (psycopg.errors.DeadlockDetected('deadlock detected'),
                      psycopg.errors.SerializationFailure('could not serialize access')):
            def aborted(*args, **kwargs):
                raise OperationalError(str(cause)) from cause
            with self.subTest(cause=type(cause).__name__), mock.patch.object(UpdateView, 'post', aborted):
                response = client.post(url, site_data(name='Renamed', code='BG', version='1'), follow=True)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'Someone else saved at the same moment: nothing was saved. Send it again.')
        self.assertEqual(Site.objects.get().name, 'Bergen')

    def test_a_button_comes_back_to_the_page_that_held_it(self):
        """COR-9: a button's address only takes a form sent; the person was led there, to an empty page (405), and the
        sentence waited for some later page."""
        from unittest import mock

        import psycopg
        from django.db import OperationalError

        def aborted(*args, **kwargs):
            raise OperationalError('deadlock') from psycopg.errors.DeadlockDetected('deadlock detected')
        client = Client()
        client.force_login(self.user)
        held = reverse('hr:production_attendancerecord_list')
        with mock.patch('hr.services.clock_in', aborted):
            response = client.post(reverse('hr:production_punch', args=['in']), follow=True,
                                   headers={'referer': f'http://testserver{held}'})
        self.assertEqual([where for where, _ in response.redirect_chain], [held])
        self.assertContains(response, 'Someone else saved at the same moment: nothing was saved. Send it again.')


class LockRankTests(SimpleTestCase):
    def test_parents_are_locked_the_fish_first_then_from_the_unit_up_to_the_site(self):
        from ..models import Batch, System
        ranked = sorted((Site, System, Batch, ProductionDepartment, Tank), key=softdelete._lock_rank)
        self.assertEqual(ranked, [Batch, Tank, System, ProductionDepartment, Site])
