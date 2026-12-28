"""Who would be told now (alarms.read.told_now, on Alarm recipients): the outbox's answer, before the alarm. It is held to
the real pass, step by step; who is on shift is named only to who may know it."""
from datetime import datetime, time

from django.urls import reverse

from core.island_props import props_of
from farm.models.site import zone_of
from farm.stock.dates import site_today
from farm.tests.helpers import role
from hr.models import Shift, ShiftAssignment
from hr.tests.helpers_people import employee, place

from .. import read, services
from ..models import Notification
from . import AlarmsCase


class ToldNowTests(AlarmsCase):
    reaches_nobody = 'a level of its rules names people on shift, and nobody is'

    def setUp(self):
        super().setUp()
        self.manager.last_name = 'Berg'
        self.manager.save()
        self.reader = self.keeper
        self.reader.groups.add(role('Rule reader', 'view_recipientrule'))

    def on_duty_at_noon(self, person):
        """`person` planned from 8 to 16 today at Bergen; today's noon there."""
        row, today = employee(f'E-{person.pk}', '', '', user=person), site_today(self.bergen)
        place(row, self.hall)
        ShiftAssignment.objects.create(employee=row, day=today, shift=Shift.objects.create(
            name='Day', code='DAY', starts_at=time(8), ends_at=time(16)))
        return datetime.combine(today, time(12), zone_of(self.bergen))

    def told(self, place, severity='critical', at=None):
        """[(minutes after, level, names, unnamed)] of one place."""
        steps = next(dict(answer)[severity] for places, answer in read.told_now(self.reader, at or self.now)
                     if place in places)
        return [(step.after.total_seconds() / 60, step.level, step.names, step.unnamed) for step in steps]

    def test_it_is_what_the_pass_does_then(self):
        """Level 0 names those on shift and nobody is, level 1 the manager, level 3 the operators, a warning only them."""
        self.rule(on_shift_only=True, min_severity='critical')
        self.rule(level=1, user=self.manager, min_severity='critical')
        self.rule(level=3)
        self.assertEqual(self.told(str(self.bergen)), [(0, 0, [], 0), (0, 1, ['Mona Berg'], 0), (5, 3, ['Ola'], 0)])
        self.assertEqual(self.told(str(self.bergen), 'warning'), [(0, 3, ['Ola'], 0)])
        self.assertEqual(self.told(str(self.oslo)), [])
        alarm = services.open_alarm(source='water_limit', site=self.bergen, point=self.mid1, parameter='ph',
                                    severity='critical', at=self.now, summary='T-01 pH 5.5')
        for minutes in (0, 4, 5):
            self.loop(minutes)
            queued = Notification.objects.filter(alarm=alarm, kind='alarm').order_by('id')
            self.assertEqual(
                [(row.level, row.recipient) for row in queued],
                [(1, self.manager), (3, self.operator)][:2 if minutes == 5 else 1], minutes)

    def test_a_departments_rule_has_its_own_line_and_places_with_one_answer_share_theirs(self):
        self.rule(site=None)
        self.assertEqual([places for places, _answer in read.told_now(self.reader, self.now)],
                         [[str(self.bergen), str(self.oslo)]])
        self.rule(production_department=self.hall, user=self.manager)
        self.assertEqual([places for places, _answer in read.told_now(self.reader, self.now)],
                         [[str(self.bergen), str(self.oslo)], [f'{self.bergen} › Hall A']])
        self.assertEqual(self.told(f'{self.bergen} › Hall A'), [(0, 0, ['Mona Berg', 'Ola'], 0)])

    def test_who_is_on_shift_is_named_only_to_who_may_know_it(self):
        self.rule(on_shift_only=True)
        self.assertEqual(self.told(str(self.bergen)), [])                              # nobody at any level: no step
        noon = self.on_duty_at_noon(self.operator)
        self.assertEqual(self.told(str(self.bergen), at=noon), [(0, 0, [], 1)])                  # the rules, and no schedule
        self.reader.groups.add(role('Schedule reader', 'view_shiftassignment'))
        self.assertEqual(self.told(str(self.bergen), at=noon), [(0, 0, [], 1)])                  # not of their team
        self.hall.manager = self.reader
        self.hall.save()
        self.assertEqual(self.told(str(self.bergen), at=noon), [(0, 0, ['Ola'], 0)])
        self.reader.groups.remove(self.reader.groups.get(name='Schedule reader'))
        self.assertEqual(self.told(str(self.bergen), at=noon), [(0, 0, [], 1)])

    def test_the_page_says_it_in_both_looks_above_the_rules(self):
        self.rule(on_shift_only=True, min_severity='critical')
        self.rule(level=1, user=self.manager, min_severity='critical')
        self.client.force_login(self.reader)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('alarms:recipientrule_list'), {'ui': look})
                text = page.content.decode()
                table = text[text.index('data-told-now'):]
                table = table[:table.index('</table>')]
                for said in (str(self.bergen), str(self.oslo), 'Level 0: nobody now', 'At once:', 'Mona Berg'):
                    self.assertIn(said, table)
                self.assertEqual(table.count('data-status="critical"'), 1)               # Oslo: a critical tells nobody
                self.assertEqual(table.count('Nobody'), 3)                               # and a warning nobody anywhere
                rules = text.index('class="data-table"' if look == 'classic' else 'data-island="list-page"')
                self.assertLess(text.index('data-told-now'), rules)
        self.assertTrue(props_of(text, 'list-page')['table']['rows'])
        self.manager.is_active = False
        self.manager.save()
        self.assertNotContains(self.client.get(reverse('alarms:recipientrule_list')), 'At once:')
