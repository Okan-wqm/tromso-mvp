"""What waits for a person's own act is a row of Needs attention on Production › Overview (config/attention.py): the plans
whose day passed (the owner's suggestions, D3), the courses whose last day is still to be confirmed (A8) and the shifts ahead
that nobody the alarms count on has (B2). The same row in both looks, from its area's one reader, only for a person who may
open the page where it is dealt with, and no row, never a nought, when nothing waits."""
import re
from datetime import timedelta
from html import unescape

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from alarms.tests.test_empty_shifts import EmptyShiftCase
from core.island_props import props_of
from hr.models import ShiftAssignment
from hr.tests.helpers_plan import d

from .. import withdrawal_gate
from ..models import Treatment
from .helpers import role
from .test_last_day_confirmed import LastDayCase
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
        for days in range(1, 7):                                 # more than the row names, so they are counted
            self.plan(-days)
        self.page(reader, 'classic')                             # what the first request reads once
        with CaptureQueriesContext(connection) as few:
            self.page(reader, 'classic')
        for days in range(7, 40):
            self.plan(-days)
        with CaptureQueriesContext(connection) as many:
            self.page(reader, 'classic')
        self.assertEqual(len(many), len(few))


class LastDaysOnTheOverviewTests(Asks, LastDayCase):
    def test_a_course_nobody_has_confirmed_is_a_row_for_who_may_say_it(self):
        keeper = self.someone('keeper', 'view_treatment', 'change_treatment')
        self.planned(last=-1)                                    # its last day is tomorrow
        self.assertEqual(self.rows(keeper, 'last-day'), [])
        self.planned(last=0)
        [(said, url)] = self.rows(keeper, 'last-day')
        self.assertTrue(said.startswith('Given as planned? 1 last day to confirm Salmosan vet. T-01 '), said)
        self.assertIn('Say whether each was given until its planned last day: the withdrawal counts from that day.', said)
        self.client.force_login(keeper)
        for look in ('classic', 'next'):
            self.assertEqual(len(self.client.get(f'{url}&ui={look}').context['rows']), 1)
        self.assertEqual(self.rows(self.someone('reader', 'view_treatment'), 'last-day'), [])      # who may only read it

    def test_a_course_whose_last_day_can_no_longer_be_changed_waits_on_treatments_alone(self):
        keeper = self.someone('keeper', 'view_treatment', 'change_treatment')
        old = self.planned(last=0)
        with withdrawal_gate.opened('test fixture: a course of last year'):
            Treatment.objects.filter(pk=old.pk).update(start_date=self.day(400), end_date=self.day(395),
                                                       created_at=timezone.now() - timedelta(days=400))
        self.assertEqual(self.open(), [old.pk])
        self.assertEqual(self.rows(keeper, 'last-day'), [])


class EmptyShiftsOnTheOverviewTests(Asks, EmptyShiftCase):
    def test_the_row_says_what_the_alarms_own_page_says(self):
        reader = self.someone('rules', 'view_recipientrule', 'view_task')
        self.assertEqual(self.rows(reader, 'shift'), [])
        self.free(6)
        self.free(8)
        [(said, url)] = self.rows(reader, 'shift')
        self.assertEqual(url, reverse('alarms:recipientrule_list'))
        self.assertTrue(said.startswith(f'Nobody on shift for alarms {self.site} · Critical '), said)
        listed = words(re.search(r'<p [^>]*data-empty-shift>(.*?)</p>', self.client.get(url).content.decode(), re.S)[1])
        self.assertEqual(listed.replace(':', '', 1), said.removeprefix('Nobody on shift for alarms ')
                         .removesuffix(' Alarm recipients'))

    def test_who_plans_the_shifts_is_led_to_the_schedule_and_told_of_their_own_people_only(self):
        ShiftAssignment.objects.filter(day__gte=d(9)).delete()                   # the plan ends on the 8th
        self.lead.groups.add(role('Schedule reader', 'view_shiftassignment'))
        self.lead_b.groups.add(role('Schedule reader B', 'view_shiftassignment', 'change_shiftassignment'))
        [(said, url)] = self.rows(self.lead, 'shift')
        self.assertEqual(url, reverse('hr:production_shiftassignment_list'))
        self.assertTrue(said.startswith('No shift plan yet for alarms '), said)
        self.assertEqual(self.rows(self.lead_b, 'shift'), [])                    # another department's
        self.assertEqual(self.rows(self.someone('tasks', 'view_task'), 'shift'), [])
