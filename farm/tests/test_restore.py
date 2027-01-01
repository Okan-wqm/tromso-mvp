"""A deleted record can be brought back from the admin, checked like a new one."""
from unittest import mock

from django.apps import apps
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import softdelete
from core.models import AuditedModel, AuditLog

from ..models import Equipment, EquipmentType, ProductionDepartment, SamplingPoint, Site, Species, System, Tank
from .helpers import role
from .test_stock import make_unit
from core.testing import delete_confirmed


class RestoreTestCase(TestCase):
    def setUp(self):
        self.admin_user = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.site = Site.objects.create(name='Bergen', code='BG')
        self.system = System.objects.create(site=self.site, name='RAS', code='RAS-1')


class RestoreTests(RestoreTestCase):
    def test_a_restored_record_is_live_again_and_the_change_is_logged(self):
        self.system.soft_delete(self.admin_user)
        softdelete.restore(System.all_objects.get(), self.admin_user)
        system = System.objects.get()
        self.assertEqual((system.is_deleted, system.deleted_at, system.deleted_by, system.version, system.updated_by),
                         (False, None, None, 3, self.admin_user))
        self.assertEqual(AuditLog.objects.get(action='restore').entity_label, 'RAS (RAS-1)')

    def test_it_is_refused_while_a_record_it_points_at_is_deleted(self):
        self.system.soft_delete(self.admin_user)
        self.site.soft_delete(self.admin_user)
        with self.assertRaisesMessage(ValidationError, 'Site “Bergen (BG)” is deleted.'):
            softdelete.restore(System.all_objects.get(), self.admin_user)
        self.assertEqual(System.objects.count(), 0)
        softdelete.restore(Site.all_objects.get(), self.admin_user)
        softdelete.restore(System.all_objects.get(), self.admin_user)
        self.assertEqual(System.objects.count(), 1)

    def test_it_is_refused_when_the_code_was_taken_meanwhile(self):
        self.system.soft_delete(self.admin_user)
        System.objects.create(site=self.site, name='New RAS', code='RAS-1')
        with self.assertRaisesMessage(ValidationError, 'This site already has a system with this code.'):
            softdelete.restore(System.all_objects.get(code='RAS-1', is_deleted=True), self.admin_user)
        self.assertEqual(AuditLog.objects.filter(action='restore').count(), 0)

    def test_what_the_same_delete_took_with_it_comes_back_with_it(self):
        # F-029, F-067: a restore reverses the delete it undoes; a record deleted on its own before stays deleted.
        child = System.objects.create(site=self.site, name='Loop', code='LP', parent=self.system)
        earlier = System.objects.create(site=self.site, name='Old loop', code='OL', parent=self.system)
        self.client.force_login(self.admin_user)
        delete_confirmed(self.client, reverse('farm:system_delete', args=[earlier.pk]))
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.system.pk]))
        self.assertEqual(System.objects.count(), 0)
        softdelete.restore(System.all_objects.get(pk=self.system.pk), self.admin_user)
        self.assertEqual(set(System.objects.all()), {System.objects.get(pk=self.system.pk), System.objects.get(pk=child.pk)})
        self.assertTrue(System.all_objects.get(pk=earlier.pk).is_deleted)
        self.assertEqual(sorted(AuditLog.objects.filter(action='restore').values_list('entity_label', flat=True)),
                         ['Loop (LP)', 'RAS (RAS-1)'])

    def test_a_site_comes_back_with_its_production_departments(self):
        department = ProductionDepartment.objects.create(site=self.site, name='Hall', code='HA')
        self.client.force_login(self.admin_user)
        delete_confirmed(self.client, reverse('farm:site_delete', args=[self.site.pk]))
        softdelete.restore(Site.all_objects.get(), self.admin_user)
        self.assertEqual(ProductionDepartment.objects.get(), department)
        self.assertEqual(System.objects.get(), self.system)

    def test_a_site_comes_back_with_everything_in_it(self):
        """A unit asked whether its department is on a site, and read the department as it had been before the restore, deleted:
        no site and no department with a unit or a machine in it ever came back."""
        hall = ProductionDepartment.objects.create(site=self.site, name='Hall', code='HA')
        unit = make_unit('T-01', hall, system=self.system)
        pump = Equipment.objects.create(name='Pump', code='P-1', production_department=hall, specifications={'flowRate': 100},
                                        equipment_type=EquipmentType.objects.get(code='pump-centrifugal'))
        points = list(SamplingPoint.objects.values_list('pk', flat=True))
        for record in (hall, self.site):
            with self.subTest(record=str(record)):
                with transaction.atomic():
                    plan = softdelete.plan_delete(record)
                    softdelete.execute(plan, self.admin_user)
                self.assertFalse(type(unit).objects.filter(pk=unit.pk).exists() or type(pump).objects.filter(pk=pump.pk).exists())
                softdelete.restore(type(record).all_objects.get(pk=record.pk), self.admin_user)
                for gone in (record, *plan.cascade):
                    self.assertTrue(type(gone).objects.filter(pk=gone.pk).exists(), gone)
                self.assertCountEqual(SamplingPoint.objects.values_list('pk', flat=True), points)
                self.assertEqual(type(unit).objects.get(pk=unit.pk).system, self.system)

    def test_what_went_along_is_read_in_as_many_statements_whatever_its_number(self):
        hall = ProductionDepartment.objects.create(site=self.site, name='Hall', code='HA')
        said = []
        for first, last in ((1, 2), (2, 8)):
            for number in range(first, last):
                make_unit(f'T-{number}', hall)
            with transaction.atomic():
                softdelete.execute(softdelete.plan_delete(hall), self.admin_user)
            gone = ProductionDepartment.all_objects.get(pk=hall.pk)
            with CaptureQueriesContext(connection) as asked:
                found = softdelete.taken_with(gone)
            said.append(len(asked))
            self.assertEqual(sum(isinstance(each, Tank) for each in found), last - 1)
            softdelete.restore(gone, self.admin_user)
        self.assertEqual(said[0], said[1])

    def test_a_record_restored_meanwhile_is_not_restored_twice(self):
        # F-003: two restores of one record take turns on its row; the second finds it live.
        self.system.soft_delete(self.admin_user)
        stale = System.all_objects.get()
        softdelete.restore(System.all_objects.get(), self.admin_user)
        with self.assertRaisesMessage(ValidationError, 'is not deleted'):
            softdelete.restore(stale, self.admin_user)
        self.assertEqual(AuditLog.objects.filter(action='restore').count(), 1)

    def test_a_clash_only_the_database_catches_is_refused_as_a_reason_not_a_failure(self):
        # F-003: the code taken by a record committed between the check and the write.
        self.system.soft_delete(self.admin_user)
        System.objects.create(site=self.site, name='New RAS', code='RAS-1')
        with mock.patch.object(System, 'validate_constraints'), mock.patch.object(System, 'validate_unique'):
            with self.assertRaises(ValidationError):
                softdelete.restore(System.all_objects.get(code='RAS-1', is_deleted=True), self.admin_user)
        self.assertEqual(System.objects.count(), 1)


class AdminTests(RestoreTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin_user)

    def test_every_record_type_of_every_app_is_in_the_admin_without_being_listed_by_hand(self):
        # Every app's records, not only the farm's: a new app's deleted records can be restored, or this fails (OUR-25).
        # Messages are the one exception, on purpose: the platform admin is not a member of other people's
        # conversations, and the Django admin does not list the messaging tables (README, Messages).
        records = [model for config in apps.get_app_configs() for model in config.get_models()
                   if issubclass(model, AuditedModel) and config.label != 'messaging']
        self.assertGreaterEqual(len({model._meta.app_label for model in records}), 4)
        for model in records:
            self.assertIn(model, admin.site._registry, model.__name__)

    def test_the_admin_shows_deleted_records_but_cannot_edit_or_delete_anything(self):
        self.system.soft_delete(self.admin_user)
        page = self.client.get(reverse('admin:farm_system_changelist'))
        self.assertContains(page, 'RAS')
        self.assertNotContains(page, reverse('admin:farm_system_add'))
        change = reverse('admin:farm_system_change', args=[self.system.pk])
        self.assertEqual(self.client.post(change, {'name': 'Hacked'}).status_code, 403)
        self.assertEqual(delete_confirmed(self.client,
                                          reverse('admin:farm_system_delete', args=[self.system.pk])).status_code, 403)
        self.assertEqual(System.all_objects.get().name, 'RAS')

    def restore_via_admin(self, *records):
        return self.client.post(reverse('admin:farm_system_changelist'), {
            'action': 'restore', '_selected_action': [str(r.pk) for r in records],
        }, follow=True)

    def test_the_restore_action_brings_records_back(self):
        self.system.soft_delete(self.admin_user)
        response = self.restore_via_admin(self.system)
        self.assertContains(response, '1 record restored.')
        self.assertEqual(System.objects.count(), 1)

    def test_the_restore_action_explains_why_a_record_stays_deleted(self):
        self.system.soft_delete(self.admin_user)
        self.site.soft_delete(self.admin_user)
        response = self.restore_via_admin(self.system)
        self.assertContains(response, 'was not restored: Site “Bergen (BG)” is deleted.')
        self.assertEqual(System.objects.count(), 0)

    def test_restoring_needs_the_edit_permission_of_the_record_type(self):
        staff = get_user_model().objects.create_user('ola', 'ola@example.com', 'x', is_staff=True)
        staff.groups.add(role('Read only', 'view_system'))
        self.client.force_login(staff)
        self.system.soft_delete(self.admin_user)
        self.assertEqual(self.client.get(reverse('admin:farm_system_changelist')).status_code, 200)
        self.restore_via_admin(self.system)
        self.assertEqual(System.objects.count(), 0)


    def test_users_and_roles_cannot_be_changed_in_the_admin_where_nothing_is_logged(self):
        for url in ('admin:auth_user_changelist', 'admin:auth_group_changelist'):
            with self.assertRaises(Exception):   # no such route: they have their own screens
                reverse(url)
        self.assertEqual(self.client.get('/admin/auth/user/').status_code, 404)


class DeleteConfirmationPromiseTests(RestoreTestCase):
    def test_what_the_confirmation_promises_is_true_for_every_farm_record_type(self):
        # "The platform admin can bring it back on the page Deleted records": a type missing there would make that a lie.
        department = ProductionDepartment.objects.create(site=self.site, name='Hall', code='HA')
        species = Species.objects.create(common_name='Atlantic salmon', scientific_name='Salmo salar', code='SAL',
                                         saltwater=True)
        self.client.force_login(self.admin_user)
        for url in (reverse('farm:site_delete', args=[self.site.pk]),
                    reverse('farm:productiondepartment_delete', args=[department.pk]),
                    reverse('farm:system_delete', args=[self.system.pk]),
                    reverse('farm:species_delete', args=[species.pk])):
            self.assertContains(self.client.get(url), 'can bring it back on the page Deleted records')
        for name in ('site', 'productiondepartment', 'system', 'species'):
            self.assertEqual(self.client.get(reverse(f'admin:farm_{name}_changelist')).status_code, 200)

    def test_a_record_its_service_alone_writes_is_not_promised_a_restore(self):
        """The review of the HR branch, F-2: the admin offers no restore of a planned day, so the confirmation, in both
        looks, says it is entered again on its page instead."""
        from datetime import date, time

        from hr.models import Employee, Shift, ShiftAssignment
        person = Employee.objects.create(employee_number='E-1', last_name='Alfa', joined_on=date(2026, 1, 1))
        shift = Shift.objects.create(name='Early', code='EARLY', starts_at=time(6), ends_at=time(14))
        plan = ShiftAssignment.objects.create(employee=person, day=date(2026, 3, 2), shift=shift)
        self.client.force_login(self.admin_user)
        url = reverse('hr:shiftassignment_delete', args=[plan.pk])
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(url, {'ui': look})
                self.assertNotContains(page, 'can bring it back')
                self.assertContains(page, 'It does not come back: one deleted by mistake is entered again on its page.')


class ConfirmedVersionTests(RestoreTestCase):
    """The review of the HR branch, F-3: a delete is of the record as the person confirmed it. The confirmation carries
    its version, as an edit does, and a record changed since is not deleted: said, as an edit is."""

    def test_the_confirmation_carries_the_version_in_both_looks(self):
        self.client.force_login(self.admin_user)
        url = reverse('farm:system_delete', args=[self.system.pk])
        self.assertContains(self.client.get(url, {'ui': 'classic'}), 'name="version" value="1"')
        self.assertEqual(self.client.get(url, {'ui': 'next'}).context['props']['version'], 1)

    def test_a_delete_that_confirms_no_version_is_refused(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('farm:system_delete', args=[self.system.pk]))
        self.assertContains(response, 'This delete was not confirmed', status_code=400)
        self.assertFalse(System.all_objects.get(pk=self.system.pk).is_deleted)
        self.assertEqual(delete_confirmed(self.client,
                                          reverse('farm:system_delete', args=[self.system.pk])).status_code,
                         302)
        self.assertTrue(System.all_objects.get(pk=self.system.pk).is_deleted)

    def test_a_record_without_a_version_has_nothing_to_confirm_and_deletes(self):
        """Review 4, R4-2: only a versioned record (an AuditedModel) must post its version; a role is erased outright."""
        from django.contrib.auth.models import Group
        role = Group.objects.create(name='Short-lived role')
        self.client.force_login(self.admin_user)
        self.assertEqual(self.client.post(reverse('core:group_delete', args=[role.pk])).status_code, 302)
        self.assertFalse(Group.objects.filter(pk=role.pk).exists())

    def test_a_record_changed_since_its_confirmation_is_not_deleted(self):
        self.client.force_login(self.admin_user)
        System.objects.filter(pk=self.system.pk).update(name='RAS renamed', version=2)      # someone else's edit
        response = delete_confirmed(self.client, reverse('farm:system_delete', args=[self.system.pk]), {'version': '1'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(System.all_objects.get(pk=self.system.pk).is_deleted)
        said = [str(message) for message in response.wsgi_request._messages]
        self.assertTrue(any('This system was changed while you were looking at it' in text for text in said), said)
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.system.pk]), {'version': '2'})
        self.assertTrue(System.all_objects.get(pk=self.system.pk).is_deleted)

    def test_a_record_that_would_go_along_since_the_confirmation_is_shown_first(self):
        """COR-4: the confirmation of a site named its one hall; a second hall with its loop, made meanwhile, was deleted
        with it, never named. Both looks; what the site keeps as it is changes nothing."""
        self.client.force_login(self.admin_user)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                site = Site.objects.create(name=f'Skarvøy {look}', code=look[:3].upper())
                ProductionDepartment.objects.create(name='Hall Nord', code=f'N{look[0]}', site=site)
                url = reverse('farm:site_delete', args=[site.pk])

                def shown():
                    page = self.client.get(url, {'ui': look})
                    self.assertContains(page, 'Hall Nord')
                    return page.context['version'] if look == 'classic' else page.context['props']['version']
                seen = shown()
                south = ProductionDepartment.objects.create(name='Hall South', code=f'S{look[0]}', site=site)
                loop = System.objects.create(name='Loop 9', code=f'L{look[0]}', site=site, production_department=south)
                page = self.client.post(url, {'version': seen}, follow=True)
                self.assertContains(page, 'This site was changed while you were looking at it')
                self.assertContains(page, 'Hall South')
                for record in (site, south, loop):
                    record.refresh_from_db()
                    self.assertFalse(record.is_deleted, record)
                self.assertEqual(self.client.post(url, {'version': site.version}).status_code, 302)    # the version alone
                self.assertFalse(Site.all_objects.get(pk=site.pk).is_deleted)
                self.client.post(url, {'version': shown()})
                for record in (site, south, loop):
                    self.assertTrue(type(record).all_objects.get(pk=record.pk).is_deleted, record)

    def test_what_is_in_the_way_is_said_before_what_changed(self):
        self.client.force_login(self.admin_user)
        with mock.patch.object(System, 'delete_blockers', return_value=['A pump still runs.']):
            response = self.client.post(reverse('farm:system_delete', args=[self.system.pk]), {'version': '7'})
        said = [str(message) for message in response.wsgi_request._messages]
        self.assertTrue(any('A pump still runs.' in text for text in said), said)
        self.assertFalse(System.all_objects.get(pk=self.system.pk).is_deleted)
