"""What waits for a person's own act is a row of Needs attention on Production › Overview (config/attention.py): the plans
whose day passed (the owner's suggestions, D3). The same row in both looks, from its area's one reader, only for a person who may
open the page where it is dealt with, and no row, never a nought, when nothing waits."""
import re
from html import unescape

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.island_props import props_of

from .helpers import role
from .test_plan_enough import PlanCase

NOTHING = 'Nothing needs attention'


def words(html):
    return ' '.join(unescape(re.sub(r'<svg.*?</svg>|<[^>]+>', ' ', html, flags=re.S)).split())


class Asks:
    """The page as one person reads it, in both looks."""

    def page(self, person, look):
        self.client.force_login(person)
        response = self.client.get(reverse('production_home'), {'ui': look})
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def rows(self, person, kind):
        """[(what the row says, its address)] of a kind, the same in both looks."""
        old, new = self.page(person, 'classic'), self.page(person, 'next')
        classic = [(words(row), unescape(re.findall(r'href="([^"]*)"', row)[-1]))
                   for row in re.findall(rf'<li [^>]*data-attention="{kind}">.*?</li>', old, re.S)]
        attention = props_of(new, 'production')['attention']
        island = [(' '.join([row['chip']['text'], row['title'], row['sub'], row['link']['label']]), row['link']['href'])
                  for row in (attention or {'rows': []})['rows'] if row['kind'] == kind]
        self.assertEqual(classic, island)
        for html in (old, new):
            head = re.search(r'<div class="ui-head-status">(.*?)</div>', html, re.S)
            self.assertFalse(classic and NOTHING in (head.group(1) if head else ''))
        return classic

    def someone(self, name, *codenames):
        person = get_user_model().objects.create_user(name, f'{name}@example.com')
        person.groups.add(role(f'{name} role', *codenames))
        return person


class OverduePlansOnTheOverviewTests(Asks, PlanCase):
    def test_the_plans_whose_day_passed_are_a_row_that_opens_exactly_those(self):
        reader = self.someone('planner', 'view_handlingplanitem')
        self.plan(5)
        self.assertEqual(self.rows(reader, 'plans'), [])
        for days in range(1, 8):
            self.plan(-days)
        [(said, url)] = self.rows(reader, 'plans')
        self.assertTrue(said.startswith('Overdue 7 overdue plans Harvest T-01 '), said)
        self.assertIn('and 2 more. Record what was done from its plan, move the plan to a new day, or cancel it.', said)
        for look in ('classic', 'next'):
            self.assertIn('7 overdue plans', re.search(r'<div class="ui-head-status">(.*?)</div>', self.page(reader, look), re.S)[1])
            self.assertEqual(len(self.client.get(f'{url}&ui={look}').context['objects']), 7)

    def test_a_person_who_may_not_read_the_plans_is_told_nothing_of_them(self):
        self.plan(-3)
        self.assertEqual(self.rows(self.someone('tasks', 'view_task'), 'plans'), [])

    def test_the_overview_reads_no_more_as_plans_pass(self):
        reader = self.someone('planner', 'view_handlingplanitem')
        self.plan(-1)
        self.page(reader, 'classic')                             # what the first request reads once
        with CaptureQueriesContext(connection) as few:
            self.page(reader, 'classic')
        for days in range(2, 40):
            self.plan(-days)
        with CaptureQueriesContext(connection) as many:
            self.page(reader, 'classic')
        self.assertEqual(len(many), len(few))
