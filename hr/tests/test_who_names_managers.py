"""Whose people a person sees is decided by the manager of a department, a production department's as an office department's, so
only a holder of Everyone on Employees names one (hr.scope.names_managers): on both forms, by a restore, on every way in."""
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

from core import access, softdelete
from core.crud import Resource
from core.models import AuditLog
from farm.models import ProductionDepartment, Site

from .. import roles, scope
from ..models import OfficeDepartment
from .helpers import user
from .helpers_people import PeopleTestCase

WHY = 'Everyone on Employees'
VERBS = ('view', 'add', 'change', 'delete')


def values(site, model, **fields):
    more = {'type': 'hatchery', 'capacity': '', 'notes': ''} if model is ProductionDepartment else {'parent': '', 'description': ''}
    return {'name': 'Hall C', 'code': 'HAL-C', 'site': str(site.pk), 'manager': '', 'status': 'active', **more, **fields}


class WhoNamesManagersCase(PeopleTestCase):
    """`clerk` sets up departments of both kinds, with every right on them and none on people's reach."""

    def setUp(self):
        super().setUp()
        names = [f'{verb}_{model}' for model in ('productiondepartment', 'officedepartment', 'site') for verb in VERBS]
        self.clerk = user('clerk', *names, 'view_employee', 'all_production_employee')
        self.keeper = user('keeper', *names, 'view_employee', 'all_employee')

    def pages(self):
        """(model, its create page, its edit page of `pk`) of both kinds of department."""
        for model, app in ((ProductionDepartment, 'farm'), (OfficeDepartment, 'hr')):
            name = f'{app}:{model._meta.model_name}'
            yield model, reverse(f'{name}_create'), lambda pk, name=name: reverse(f'{name}_edit', args=[pk])


class OnTheFormTests(WhoNamesManagersCase):
    def test_a_clerk_makes_and_edits_a_department_and_its_manager_stays(self):
        for model, create, edit in self.pages():
            with self.subTest(model=model.__name__):
                self.client.force_login(self.clerk)
                self.client.post(create, values(self.site, model, manager=str(self.clerk.pk)))
                made = model.objects.get(code='HAL-C')
                self.assertIsNone(made.manager)
                model.objects.filter(pk=made.pk).update(manager=self.lead_a)
                self.client.post(edit(made.pk), values(self.site, model, name='Hall D', manager=str(self.clerk.pk), version='1'))
                made.refresh_from_db()
                self.assertEqual((made.name, made.manager), ('Hall D', self.lead_a))
                self.client.post(edit(made.pk), values(self.site, model, name='Hall D', manager='', version='2'))
                made.refresh_from_db()
                self.assertEqual(made.manager, self.lead_a)         # nor taken away

    def test_naming_themselves_shows_them_nobody(self):
        """What it would have given: the people of the department, their leave and their attendance."""
        role = Group.objects.get(name='clerk role')
        role.permissions.remove(roles.permission('hr.all_production_employee'))
        clerk = get_user_model().objects.get(pk=self.clerk.pk)
        self.client.force_login(clerk)
        self.client.post(reverse('farm:productiondepartment_edit', args=[self.dept_b.pk]), values(
            self.site, ProductionDepartment, name=self.dept_b.name, code=self.dept_b.code, manager=str(clerk.pk), version='1'))
        self.assertEqual(list(scope.team(clerk, realm=scope.PRODUCTION)), [])

    def test_the_field_says_why_in_both_looks(self):
        for model, create, edit in self.pages():
            made = model.objects.create(name='Hall C', code='HAL-C', site=self.site, manager=self.lead_a)
            for ui in ('classic', 'next'):
                with self.subTest(model=model.__name__, ui=ui):
                    for person, said in ((self.clerk, True), (self.keeper, False)):
                        self.client.force_login(person)
                        for page in (create, edit(made.pk)):
                            answer = self.client.get(page, {'ui': ui})
                            self.assertEqual(answer.context['form'].fields['manager'].disabled, said)
                            (self.assertContains if said else self.assertNotContains)(answer, WHY)

    def test_a_holder_of_everyone_names_and_takes_away(self):
        self.client.force_login(self.keeper)
        for model, create, edit in self.pages():
            with self.subTest(model=model.__name__):
                self.client.post(create, values(self.site, model, manager=str(self.lead_a.pk)))
                made = model.objects.get(code='HAL-C')
                self.assertEqual(made.manager, self.lead_a)
                self.client.post(edit(made.pk), values(self.site, model, version='1'))
                made.refresh_from_db()
                self.assertIsNone(made.manager)


class OnEveryWayInTests(WhoNamesManagersCase):
    def models_with_a_manager(self):
        User = get_user_model()
        return [model for model in apps.get_models() for field in model._meta.concrete_fields
                if field.name == 'manager' and field.related_model is User]

    def test_every_kind_of_department_asks_the_one_rule(self):
        """Found, not listed: a model that gets a manager later is held to it on its form and by a restore."""
        found = self.models_with_a_manager()
        self.assertCountEqual(found, [ProductionDepartment, OfficeDepartment])
        for model in found:
            with self.subTest(model=model.__name__):
                forms = [tab.form_class for tab in Resource.registry if tab.model is model]
                self.assertTrue(forms)
                for form in forms:
                    self.assertTrue(form(editor=self.clerk).fields['manager'].disabled)
                    self.assertTrue(form().fields['manager'].disabled)          # nobody named: nobody's right
                    self.assertFalse(form(editor=self.keeper).fields['manager'].disabled)
                self.assertEqual(set(model(manager=self.lead_a).withheld_on_restore(self.clerk)), {'manager'})

    def test_the_admin_site_changes_no_department(self):
        get_user_model().objects.filter(pk=self.clerk.pk).update(is_staff=True)
        self.client.force_login(self.clerk)
        for model in self.models_with_a_manager():
            made = model.objects.create(name='Hall C', code='HAL-C', site=self.site)
            url = reverse(f'admin:{model._meta.app_label}_{model._meta.model_name}_change', args=[made.pk])
            self.assertEqual(self.client.post(url, {'manager': str(self.clerk.pk)}).status_code, 403, model)
            made.refresh_from_db()
            self.assertIsNone(made.manager)

    def deleted(self, model):
        made = model.objects.create(name='Hall C', code='HAL-C', site=self.site, manager=self.clerk)
        softdelete.execute(softdelete.plan_delete(made), self.keeper)
        return model.all_objects.get(pk=made.pk)

    def test_a_clerks_restore_brings_a_department_back_without_its_manager(self):
        for model in self.models_with_a_manager():
            with self.subTest(model=model.__name__):
                made = self.deleted(model)
                notes = softdelete.restore(made, self.clerk)
                made.refresh_from_db()
                self.assertEqual((made.is_deleted, made.manager), (False, None))
                self.assertEqual(len(notes), 1)
                self.assertIn('came back without its manager “clerk”', notes[0])
                self.assertIn(WHY, notes[0])
                self.assertEqual([(row.action, row.changes.get('Manager')) for row in AuditLog.objects.filter(
                    entity_id=str(made.pk), action__in=('restore', 'update')).order_by('created_at')][-1], ('update', ['clerk', None]))

    def test_the_admins_restore_says_it(self):
        made = self.deleted(ProductionDepartment)
        get_user_model().objects.filter(pk=self.clerk.pk).update(is_staff=True)
        self.client.force_login(self.clerk)
        answer = self.client.post(reverse('admin:farm_productiondepartment_changelist'),
                                  {'action': 'restore', '_selected_action': str(made.pk)}, follow=True)
        self.assertContains(answer, 'came back without its manager')

    def test_a_holder_of_everyone_and_the_system_bring_the_manager_back(self):
        for model in self.models_with_a_manager():
            for who in (self.keeper, None):
                with self.subTest(model=model.__name__, who=who):
                    made = self.deleted(model)
                    self.assertEqual(softdelete.restore(made, who), [])
                    made.refresh_from_db()
                    self.assertEqual(made.manager, self.clerk)
                    model.objects.filter(pk=made.pk).update(code=f'OLD-{model.all_objects.count()}', name=f'Old {who}')

    def test_a_site_brought_back_by_a_clerk_brings_its_departments_without_a_manager(self):
        site = Site.objects.create(name='Far', code='FAR')
        hall = ProductionDepartment.objects.create(name='Far hall', code='FH', site=site, manager=self.clerk)
        softdelete.execute(softdelete.plan_delete(site), self.keeper)
        notes = softdelete.restore(Site.all_objects.get(pk=site.pk), self.clerk)
        hall.refresh_from_db()
        self.assertEqual((hall.is_deleted, hall.manager, len(notes)), (False, None, 1))

    def test_what_an_office_department_stands_under_stays_for_it_is_empty(self):
        """A department somebody was ever placed in is not deleted, so one that comes back shows its parent's manager nobody."""
        self.assertFalse(softdelete.plan_delete(self.dept_a).can_delete)
        top = OfficeDepartment.objects.create(name='Top', code='TOP', site=self.site, manager=self.clerk)
        below = OfficeDepartment.objects.create(name='Below', code='BEL', site=self.site, parent=top)
        softdelete.execute(softdelete.plan_delete(below), self.keeper)
        softdelete.restore(OfficeDepartment.all_objects.get(pk=below.pk), self.clerk)
        below.refresh_from_db()
        self.assertEqual(below.parent, top)


class SettingUpAFarmTests(WhoNamesManagersCase):
    """Who can finish the job of setting up departments: the platform admin, and a role with both rights."""

    def test_the_platform_admin_sets_up_a_department_with_its_manager(self):
        root = get_user_model().objects.create_superuser('root', 'root@example.com', 'x')
        self.client.force_login(root)
        for model, create, _edit in self.pages():
            self.client.post(create, values(self.site, model, manager=str(self.lead_a.pk)))
            self.assertEqual(model.objects.get(code='HAL-C').manager, self.lead_a, model)

    def test_no_starting_role_sets_up_departments(self):
        for preset in roles.PRESETS:
            self.assertFalse([name for name in preset.permissions if 'department' in name or name == scope.ALL], preset.name)

    def test_the_role_matrix_says_what_the_job_takes(self):
        said = {area.model for area in access.areas() if WHY in str(area.note)}
        self.assertEqual(said, {'farm.ProductionDepartment', 'hr.OfficeDepartment'})
