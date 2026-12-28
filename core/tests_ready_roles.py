"""The ready roles (core/roles.py, config/roles.py): a proposal the platform admin chooses from, changes and saves as any role.
Every right is one the matrix offers, every area is decided about, nobody is given one, and a role that has the name is
never written over; each is what its words say on the side of less. And the printed list of what a role opens."""
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import escape
from django.utils.timezone import localtime

from . import access, navigation, roles
from .dates import company_zone
from .models import AuditLog

# What a ready role never gives, whatever is added to one: the keys of everything else, and what silences or steers it.
NEVER = {'core.view_auditlog', 'core.change_platformsettings', 'sensors.view_credential', 'alarms.add_alarmshelve',
         'reports.view_report'}


def new_ones():
    """The ready roles of config/roles.py's own: without HR's and the experiments', whose rights are the owner's decisions."""
    from experiments.roles import PRESETS as research
    from hr.roles import PRESETS as production
    return [preset for preset in roles.ready() if preset not in (*production, *research)]


class ReadyRoleDataTests(SimpleTestCase):
    def test_every_right_is_one_the_matrix_offers_once_and_with_the_read_it_needs(self):
        offered = {area.perm(action) for area in access.areas() for action in area.actions}
        for preset in roles.ready():
            with self.subTest(role=preset.name):
                self.assertEqual(set(preset.permissions) - offered, set())
                self.assertEqual(len(preset.permissions), len(set(preset.permissions)))
                self.assertEqual(access.implied(preset.permissions), set(preset.permissions))

    def test_every_area_is_in_a_ready_role_or_left_out_on_purpose(self):
        """A new area fails here until somebody decides who opens it: a ready role, or config.roles.LEFT_OUT."""
        given = {right for preset in roles.ready() for right in preset.permissions}
        opened = {area.model for area in access.areas() if given & {area.perm(action) for action in area.actions}}
        left = {area.model for area in roles.left_out()}
        self.assertEqual({area.model for area in access.areas()} - opened - left, set())
        self.assertEqual(opened & left, set())
        from config.roles import LEFT_OUT
        self.assertEqual(sorted(LEFT_OUT), sorted(left))         # each names an area there is, once

    def test_each_errs_on_the_side_of_less(self):
        """The rule config/roles.py states: nothing is deleted or voided, no setup is changed but HR's own, one role reads people."""
        self.assertGreaterEqual(len(new_ones()), 6)
        for preset in new_ones():
            with self.subTest(role=preset.name):
                rights = set(preset.permissions)
                self.assertEqual({right for right in rights if '.delete_' in right}, set())
                self.assertEqual(rights & NEVER, set())
                self.assertEqual(any(right.startswith('hr.') for right in rights), preset.key == 'hr')
        visitor = roles.ready_role('visitor-read-only')
        self.assertEqual({right.split('.')[1].split('_')[0] for right in visitor.permissions}, {'view'})

    def test_who_records_on_the_fish_sees_every_fish(self):
        """The owner's decision C2.3 (experiments 0005): a role that cares for the fish oversees the tanks of confidential
        experiments, so a ready role that records on them is never blind to some; the others are not given it."""
        care = {'farm.add_stockoperation', 'farm.add_feedingrecord', 'farm.add_healthevent', 'farm.add_treatment',
                'farm.add_licecount'}
        for preset in roles.ready():
            self.assertEqual('experiments.oversee_experiment' in preset.permissions,
                             bool(care & set(preset.permissions)), preset.name)

    def test_each_says_what_it_is_for_and_what_it_leaves_out_and_has_a_key_of_its_own(self):
        keys = [preset.key for preset in roles.ready()]
        self.assertEqual(len(keys), len(set(keys)))
        for preset in roles.ready():
            self.assertTrue(str(preset.can).endswith('.') and str(preset.cannot).startswith('Cannot '), preset.name)


class ReadyRolePageTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        self.client.force_login(self.admin)

    def field(self, page, name):
        return page.context['form'][name].value()

    def rights(self, role):
        return {access.perm_name(permission) for permission in role.permissions.select_related('content_type')}

    def ticked(self, page):
        """{right: the box's value} of the boxes the form has ticked."""
        return {access.perm_name(permission): permission.pk for permission in access.permissions()
                if permission.pk in self.field(page, 'permissions')}

    def test_the_page_says_each_and_makes_nothing_in_both_looks(self):
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('core:group_list'), {'ui': look}), reverse('core:group_ready'))
            page = self.client.get(reverse('core:group_ready'))
            for preset in roles.ready():
                for words in (preset.name, preset.can, preset.cannot, preset.allows):
                    self.assertContains(page, escape(words), msg_prefix=f'{look} {preset.name}')
                self.assertContains(page, f'{reverse("core:group_create")}?ready={preset.key}')
            for area in roles.left_out():
                self.assertContains(page, escape(area.label))
        self.assertFalse(Group.objects.exists())

    def test_one_is_chosen_changed_and_saved_as_any_role_and_nobody_has_it(self):
        address = f'{reverse("core:group_create")}?ready=fish-health'
        page = self.client.get(address)
        self.assertEqual(self.field(page, 'name'), 'Fish health')
        ticked = self.ticked(page)
        self.assertEqual(set(ticked), set(roles.ready_role('fish-health').permissions))
        self.assertContains(page, 'Filled in from a ready role.')
        self.assertFalse(Group.objects.exists())
        del ticked['knowledge.view_document']
        self.assertEqual(self.client.post(address, {'name': 'Vet', 'permissions': list(ticked.values())}).status_code, 302)
        role = Group.objects.get()
        self.assertEqual(self.rights(role), set(ticked))
        self.assertEqual((role.name, role.user_set.count()), ('Vet', 0))
        self.assertEqual(AuditLog.objects.get(entity_type='role').user, self.admin)

    def test_the_form_in_the_new_look_is_filled_in_too_and_an_unknown_key_is_the_empty_form(self):
        self.client.get('/', {'ui': 'next'})
        page = self.client.get(reverse('core:group_create'), {'ready': 'store-keeper'})
        self.assertContains(page, 'Store keeper')
        for key in ('nobody', ''):
            page = self.client.get(reverse('core:group_create'), {'ready': key})
            self.assertFalse(self.field(page, 'name') or self.field(page, 'permissions'))

    def test_a_role_that_has_the_name_is_named_and_kept_in_any_language(self):
        """Also one named in another language than the page, and one written with other letters."""
        there = Group.objects.create(name='STORE keeper')
        with_norwegian = Group.objects.create(name=roles.ready_role('site-manager').name_in('nb'))
        page = self.client.get(reverse('core:group_ready'))
        for role, key in ((there, 'store-keeper'), (with_norwegian, 'site-manager')):
            self.assertContains(page, reverse('core:group_detail', args=[role.pk]))
            self.assertNotContains(page, f'?ready={key}"')
        page = self.client.post(reverse('core:group_create'), {'name': 'Store keeper', 'permissions': []})
        self.assertIn('name', page.context['form'].errors)
        self.assertFalse(there.permissions.exists())

    def test_only_the_platform_admin_opens_it(self):
        person = get_user_model().objects.create_user('ann', 'ann@example.com', 'x')
        self.client.force_login(person)
        self.assertEqual(self.client.get(reverse('core:group_ready')).status_code, 403)


class ReadyRoleCommandTests(TestCase):
    def run_it(self, *args, **options):
        out = StringIO()
        call_command('ready_roles', *args, stdout=out, **options)
        return out.getvalue()

    def test_without_a_name_it_lists_and_makes_nothing(self):
        said = self.run_it()
        for preset in roles.ready():
            self.assertIn(preset.key, said)
            self.assertIn(str(preset.cannot), said)
        self.assertFalse(Group.objects.exists())

    def test_it_makes_the_named_ones_once_logged_and_gives_them_to_nobody(self):
        self.assertIn('Store keeper: created.', self.run_it('store-keeper', 'hr'))
        self.assertEqual(set(Group.objects.values_list('name', flat=True)), {'Store keeper', 'HR'})
        role = Group.objects.get(name='Store keeper')
        self.assertEqual({access.perm_name(each) for each in role.permissions.select_related('content_type')},
                         set(roles.ready_role('store-keeper').permissions))
        self.assertFalse(get_user_model().objects.filter(groups__isnull=False).exists())
        entry = AuditLog.objects.get(entity_type='role', entity_label='Store keeper')
        self.assertEqual((entry.action, entry.user), ('create', None))
        role.permissions.clear()
        self.assertIn('Store keeper: exists, kept as it is.', self.run_it('store-keeper'))
        self.assertFalse(role.permissions.exists())
        self.assertEqual(AuditLog.objects.filter(entity_type='role').count(), 2)

    def test_a_name_there_is_not_makes_nothing_at_all(self):
        with self.assertRaisesMessage(CommandError, 'No such ready role: captain.'):
            self.run_it('hr', 'captain')
        self.assertFalse(Group.objects.exists())


class RoleOpensTests(TestCase):
    """The printed list of what a role opens (/roles/<id>/opens/): the menu's own answer, so the paper and the menu agree."""

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        self.client.force_login(self.admin)

    def role(self, name, *rights):
        role = Group.objects.create(name=name)
        role.permissions.set([roles.permission(right) for right in rights])
        return role

    def paper(self, role, **query):
        return self.client.get(reverse('core:group_opens', args=[role.pk]), query)

    def lines(self, page):
        """{the page's name under its heading: (its area when it has another name, what may be done, its notes)}."""
        return {(heading, str(line.label)): (str(line.area), [str(word) for word in line.done], [str(note) for note in line.notes])
                for heading, opened in page.context['pages'] for line in opened}

    def test_the_paper_and_the_menu_of_a_holder_agree_for_every_ready_role(self):
        """What the rail shows a person who holds the role alone is on the paper, and what is on the paper and not in the
        rail says why; a page of the menu that is not on the paper refuses the person at its address."""
        for preset in roles.ready():
            with self.subTest(role=preset.name):
                (name, _created), = roles.create([preset])
                person = get_user_model().objects.create_user(preset.key, f'{preset.key}@example.com', 'x')
                person.groups.add(Group.objects.get(name=name))
                self.client.force_login(self.admin)
                on_paper = navigation.opens(access.Holding(frozenset(preset.permissions)))
                said = {place.entry.url_name for place in on_paper}
                page = self.lines(self.paper(Group.objects.get(name=name)))
                self.assertEqual(len(page), len(said))
                self.client.force_login(person)
                rail = navigation.rail(self.client.get('/').wsgi_request)
                shown = {entry['url'] for panel in rail['workspaces'] for section in panel['sections']
                         for group in section['groups'] for entry in group['entries']}
                self.assertEqual(shown - {place.entry.url() for place in on_paper}, set())
                for place in on_paper:
                    if place.entry.url() not in shown:
                        self.assertTrue(page[str(place.path), str(place.entry.label)][2], place.entry.url_name)
                refused = [entry for entry in navigation.entries() if entry.perm and entry.url_name not in said]
                self.assertTrue(refused)
                for entry in refused:
                    self.assertEqual(self.client.get(entry.url()).status_code, 403, entry.url_name)

    def test_every_page_on_the_paper_opens_for_a_holder(self):
        preset = roles.ready_role('site-manager')
        roles.create([preset])
        person = get_user_model().objects.create_user('ann', 'ann@example.com', 'x')
        person.groups.add(Group.objects.get(name=preset.name))
        self.client.force_login(person)
        for place in navigation.opens(access.Holding(frozenset(preset.permissions))):
            self.assertEqual(self.client.get(place.entry.url(), follow=True).status_code, 200, place.entry.url_name)

    def test_it_says_what_may_be_done_and_what_depends_on_the_person(self):
        role = self.role('Lead', 'farm.view_stockoperation', 'farm.add_stockoperation', 'hr.view_shiftassignment',
                         'hr.crew_shiftassignment', 'hr.view_schedulingsettings', 'hr.view_holiday',
                         'experiments.oversee_experiment')
        page = self.paper(role)
        lines = self.lines(page)
        self.assertEqual(lines['Production · Operations', 'Production units'], ('', ['Read', 'Create'], []))
        self.assertEqual(lines['Production · Operations', 'Monitoring'], ('Production units', ['Read', 'Create'], []))
        self.assertEqual(lines['Company · HR · Time & shifts', 'Shift schedule'],
                         ('', ['Read', 'Crew'], ['not for a person whose HR is all in Production']))
        self.assertEqual(lines['Production · Team · Time & attendance', 'Shift schedule'], ('', ['Read', 'Crew'], []))
        self.assertEqual(lines['Company · HR · Time & shifts', 'Holidays'],
                         ('', ['Read'], ['Reached from another page: it has no line in the menu.']))
        self.assertNotIn(('Company · Facility', 'Sites'), lines)
        beside, = page.context['beside']                    # Oversee without Read opens no page and is said all the same
        self.assertEqual((str(beside.label), [str(word) for word in beside.done]), ('Experiments', ['Oversee']))
        self.assertContains(page, 'Oversee shows the fish of every confidential experiment’s tanks')
        self.assertNotContains(page, 'Read also shows the farm figures')      # said of a right the role has not
        self.assertEqual(page.context['unknown'], [])

    def test_a_right_the_matrix_does_not_offer_is_said(self):
        page = self.paper(self.role('Odd', 'auth.view_group'))
        self.assertContains(page, 'auth.view_group')
        self.assertIn(('Company · Administration', 'Roles'), self.lines(page))     # it does open the page, so it is listed

    def test_it_names_nobody_says_its_moment_and_is_reached_from_the_list_in_both_looks(self):
        role = self.role('Vet', 'farm.view_treatment')
        get_user_model().objects.create_user('kari.holder', 'kari@example.com', 'x').groups.add(role)
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('core:group_list'), {'ui': look}),
                                reverse('core:group_opens', args=[role.pk]))
            page = self.paper(role)
            self.assertContains(page, 'What the role “Vet” opens')
            self.assertContains(page, 'data-print')
            self.assertContains(page, date_format(localtime(timezone.now(), company_zone()), 'DATE_FORMAT'))
            self.assertNotContains(page, 'kari')
        self.client.force_login(get_user_model().objects.get(username='kari.holder'))
        self.assertEqual(self.paper(role).status_code, 403)
