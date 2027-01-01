"""COR-7: a page never leads a person to a page that refuses them. The status strip, the company's overview, the boards,
the feed plan, the reports and the recurring tasks drew links their reader met "You do not have permission" at. Walked on
THE test world: for each role the system offers as a starting point (core.roles.ready: config/roles.py, hr/roles.py,
experiments/roles.py) and for a person with one area alone, every link of the overviews, of each page of their menu and of
its strip, in both looks."""
import html
import re

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from experiments import roles as research
from farm.models import Site
from hr import roles as production
from hr.models import Employee

from . import navigation, roles, sealing
from .test_world import MOMENT, world
from .testing import FrozenClock

LINK = re.compile(r'"?\b(?:href|action|url|[a-z-]+(?:Url|Href))"?\s*[=:]\s*"(/[^"<>\s#]*)')
ELSEWHERE = ('/static/', '/logout/', '/language/', '/theme/')     # not a page of the person's


def links(page):
    """Every address of this site the page leads to, as drawn (href, action) or in an island's props."""
    said = html.unescape(page.content.decode()).replace('\\u0026', '&').replace('\\u003D', '=')
    return {link for link in LINK.findall(said) if not link.startswith(ELSEWHERE)}


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class NoDeadLinkTests(FrozenClock, TestCase):
    NOW = MOMENT
    ALONE = {            # one area alone: the readers the audit found, and one with every action of it
        'boards': ('monitoring.view_monitorboard',),
        'feed': ('inventory.view_inventoryoperation',),
        'feed-target': ('inventory.view_inventoryoperation', 'farm.add_productionplan'),
        'reports': ('reports.view_report', 'reports.add_report', 'reports.change_report'),
        'series': ('tasks.view_taskseries', 'tasks.add_taskseries', 'tasks.change_taskseries', 'tasks.delete_taskseries'),
    }

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        Site.objects.filter(pk=Site.objects.order_by('name').first().pk).update(production_form='')    # "Not set up for reports"
        roles.create([*production.PRESETS, *research.PRESETS])

    def person(self, name, permissions=(), role=None, employee=None):
        with sealing.system('test'):
            person = get_user_model().objects.create_user(name, f'{name}@example.com', 'x')
            for permission in permissions:
                app, codename = permission.split('.')
                person.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
            if role is not None:
                person.groups.add(Group.objects.get(name=role))
            if employee is not None:
                Employee.objects.filter(pk=employee.pk).update(user=person, first_name='', last_name='')
        return person

    def dead(self, person):
        found, client = set(), Client()
        client.force_login(person)
        starts = ['/', '/production/'] + [entry.url() for entry in navigation.entries() if entry.shown_to(person)]
        for look in ('classic', 'next'):
            client.get('/', {'ui': look})
            for start in starts:
                page = client.get(start)
                if page.status_code != 200 or page.streaming:
                    self.assertIn(page.status_code, (200, 302), start)
                    continue
                for link in links(page):
                    if link not in self.asked:
                        self.asked[link] = client.get(link).status_code
                    if self.asked[link] == 403:
                        found.add(f'{person.username}, {look}: {start} leads to {link}')
        return sorted(found)

    def test_no_page_leads_a_person_to_one_that_refuses_them(self):
        from core.ui import may_open
        in_production = [employee for employee in Employee.objects.filter(user=None)
                         if self.placed_in_production(employee)][:2]
        self.assertEqual(len(in_production), 2)
        people = [self.person(name, permissions) for name, permissions in self.ALONE.items()]
        people += [self.person(role.name.replace(' ', '.').lower(), role=role.name, employee=employee)
                   for role, employee in zip(production.PRESETS, in_production, strict=True)]
        self.assertFalse(may_open(people[-1], 'hr:today'))        # their HR is all in Production
        people.append(self.person('research', role=str(research.COLLABORATOR)))
        found = []
        for person in people:
            self.asked = {}
            found += self.dead(person)
            self.assertTrue(self.asked, person)
        self.assertEqual(found, [])

    def test_no_page_leads_a_holder_of_a_ready_role_to_one_that_refuses_them(self):
        """The company's own (config/roles.py): their rights fit together, so a page that opens offers nothing that is shut."""
        found = []
        for preset in roles.ready():
            if preset in (*production.PRESETS, *research.PRESETS):       # walked above, on their employees' own rows
                continue
            roles.create([preset])
            person, self.asked = self.person(preset.key, role=preset.name), {}
            found += self.dead(person)
            self.assertTrue(self.asked, person)
        self.assertEqual(found, [])

    def placed_in_production(self, employee):
        from hr import read
        day = MOMENT.date()
        placed = read.placements({employee.pk}, day, day)
        return employee.pk in placed and read.site_of_day(placed[employee.pk], day) is not None

    def test_the_strip_leads_a_production_person_to_productions_own_page(self):
        from core.ui import TODAY, strip, url_open
        manager = self.person('manager', role='Production manager', employee=next(
            employee for employee in Employee.objects.filter(user=None) if self.placed_in_production(employee)))
        on_site = next(item for item in strip(manager) if item['key'] == 'on_site')
        self.assertEqual(on_site['url'], reverse('hr:production_today'))
        self.assertEqual(url_open(self.admin, *TODAY), reverse('hr:today'))
        self.assertEqual(url_open(self.person('nobody'), *TODAY), '')
