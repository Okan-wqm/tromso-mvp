"""What waits for a person's own act is a row of Needs attention on Production › Overview (config/attention.py): the plans
whose day passed (the owner's suggestions, D3), the courses whose last day is still to be confirmed (A8), the withdrawals in
degree-days with no water temperature of today (A5), the probes to calibrate (A7) and the shifts ahead that nobody the
alarms count on has (B2). The same row in both looks, from its area's one reader, only for a person who may
open the page where it is dealt with, and no row, never a nought, when nothing waits."""
import re
from datetime import timedelta
from html import unescape
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from alarms.tests.test_empty_shifts import EmptyShiftCase
from core.island_props import props_of
from hr.models import ShiftAssignment
from hr.tests.helpers_plan import d
from sensors.models import Calibration, Channel
from sensors.tests import SensorsCase, make_channel

from .. import withdrawal_gate
from ..handling import check
from ..models import Treatment
from .helpers import role
from .test_health import HealthTestCase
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
        # a dialog comes back to the page it was opened on, which names the look
        classic, island = ([(said, url.replace(f'%3Fui%3D{look}', '')) for said, url in found]
                           for look, found in (('classic', classic), ('next', island)))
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
        # the new look says it once, in this row; the classic one again in a chip beside the page's name
        self.assertIn('7 overdue plans', re.search(r'<div class="ui-head-status">(.*?)</div>', self.page(reader, 'classic'), re.S)[1])
        for look in ('classic', 'next'):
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


class TemperaturesOnTheOverviewTests(Asks, HealthTestCase):
    def setUp(self):
        super().setUp()
        self.keeper = self.someone('water', 'view_stockoperation', 'view_watermeasurement', 'add_watermeasurement')

    def said(self):
        return self.rows(self.keeper, 'temperature')

    def test_a_withdrawal_that_counts_degree_days_asks_for_a_temperature_of_today(self):
        self.treat(self.medicine(degree_days=500), 6, 4)
        self.temperature(self.t1, 1, '8')
        [(said, url)] = self.said()
        self.assertEqual(said, 'No temperature today T-01 No water temperature measured today. Their medicine withdrawal counts '
                               'degree-days: a day without one is counted at an assumed temperature, or as 0 °C. Record water sample')
        self.assertTrue(url.startswith(f"{reverse('farm:water_record')}?unit={self.t1.pk}&next="), url)
        self.assertEqual(self.client.get(url).status_code, 200)
        for name, rights in (('reader', ['view_stockoperation', 'view_watermeasurement']), ('sampler', ['add_watermeasurement'])):
            with self.subTest(name=name):                        # who may not record one, or not read the stock, is not asked
                self.assertEqual(self.rows(self.someone(name, *rights), 'temperature'), [])
        self.temperature(self.t1, 0, '8')
        self.assertEqual(self.said(), [])

    def test_nothing_is_asked_while_the_course_runs_nor_for_a_withdrawal_in_days(self):
        self.treat(self.medicine(days=30), 6, 4)
        self.treat(self.medicine('Later vet.', degree_days=500), 2, 0)
        self.assertEqual(self.said(), [])

    def test_the_withdrawals_are_read_once_for_the_page(self):
        self.treat(self.medicine(degree_days=500), 6, 4)
        for look in ('classic', 'next'):
            with self.subTest(look=look), mock.patch.object(check, 'in_force_now', wraps=check.in_force_now) as asked:
                self.assertIn('No temperature today', self.page(self.keeper, look))
                self.assertEqual(asked.call_count, 1)


class CalibrationsOnTheOverviewTests(Asks, SensorsCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.keeper = get_user_model().objects.create_user('probes', 'probes@example.com', 'x')
        cls.keeper.groups.add(role('Keeps the probes', 'view_channel', 'change_channel'))

    def calibrated(self, channel, days_ago):
        Channel.objects.filter(pk=channel.pk).update(calibrate_every_days=30)
        Calibration.objects.create(channel=channel, valid_from=timezone.now() - timedelta(days=days_ago))

    def test_the_probes_whose_day_came_are_named_to_who_records_it_and_open_exactly_those(self):
        self.assertEqual(self.rows(self.keeper, 'calibration'), [])                      # no channel has a day
        self.calibrated(self.channel, 5)
        self.assertEqual(self.rows(self.keeper, 'calibration'), [])                      # its day is far
        late = make_channel(self.device, 'temperature_c', 'LATE')
        self.calibrated(late, 40)
        [(said, url)] = self.rows(self.keeper, 'calibration')
        self.assertTrue(said.startswith(f'To calibrate 1 probe to calibrate {late}: Calibration was due '), said)
        self.assertNotIn(str(self.channel), said)
        listed = self.client.get(f'{url}&ui=classic').content.decode()
        self.assertIn('LATE', listed)
        reader = get_user_model().objects.create_user('reads', 'reads@example.com', 'x')
        reader.groups.add(role('Reads the probes', 'view_channel'))
        self.assertEqual(self.rows(reader, 'calibration'), [])


class EmptyShiftsOnTheOverviewTests(Asks, EmptyShiftCase):
    def test_the_row_says_what_the_alarms_own_page_says(self):
        reader = self.someone('rules', 'view_recipientrule', 'view_task')
        self.assertEqual(self.rows(reader, 'shift'), [])
        self.free(6)
        self.free(8)
        [(said, url)] = self.rows(reader, 'shift')
        self.assertEqual(url, reverse('alarms:recipientrule_list'))
        self.assertTrue(said.startswith(f'Nobody on shift for alarms {self.site} · Critical '), said)
        [notice] = re.findall(r'data-notice="empty-shift".*?</details>', self.client.get(url).content.decode(), re.S)
        listed = words(notice.partition('>')[2])                                  # its sentence, and what it means behind "Why"
        self.assertEqual(listed.replace(':', '', 1).replace(' Why ', ' '), said.removeprefix('Nobody on shift for alarms ')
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
