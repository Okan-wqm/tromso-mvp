"""What opens most (the Alarms page's third `Show`, alarms/tally.py): every alarm opened on the days asked counted once, by the
rule, the limit or the place it is about, what a person acknowledged apart from what the system cleared; whom it called, by
name for who may read the alarm recipients alone; the way to the rule or the limit for who may open it; the same in both
looks; nothing of a hidden trial; and as many statements for a year of alarms as for a day."""
from datetime import datetime, time, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import formats, timezone

from core import sealing
from core.dates import company_today, company_zone
from core.island_props import props_of
from core.testing import LookPages, one_moment
from experiments.tests import world
from farm.models import WaterLimit
from farm.tests.helpers import point_of, role
from farm.tests.test_stock import make_unit
from sensors.models import AlarmEvent, AlarmRule
from sensors.tests import make_channel, make_connection, make_device, make_format

from .. import services, tally
from ..models import Notification
from . import AlarmsCase

FIGURES = ('opened', 'acknowledged', 'cleared', 'waiting', 'notifications')


class TallyWorld(AlarmsCase, LookPages):
    def setUp(self):
        super().setUp()
        self.desk = self.signed_in = get_user_model().objects.create_superuser('desk', 'desk@example.com', 'x')
        self.client.force_login(self.desk)
        self.t2 = make_unit('T-02', self.hall)
        device = make_device(make_connection(), make_format(), self.bergen)
        self.flow = make_channel(device, 'flow_m3_h', name='Inflow')
        self.low = AlarmRule.objects.create(kind='low', severity='warning', channel=self.flow, threshold=10)

    def at(self, days, clock=time(12)):
        """A moment of the company's day `days` ago."""
        return timezone.make_aware(datetime.combine(company_today() - timedelta(days=days), clock), company_zone())

    def water(self, parameter, days=3, severity='critical', point=None, told=(), seen=False, cleared=True, clock=time(12)):
        return self._opened(days, clock, told, seen, cleared, source='water_limit', point=point or self.mid1,
                            parameter=parameter, severity=severity, summary=f'{parameter} {severity}')

    def sensor(self, days=3, told=(), seen=False, cleared=True):
        event = AlarmEvent.objects.create(rule=self.low, channel_no=self.flow.channel_no, opened_at=self.at(days),
                                          closed_at=self.at(days) + timedelta(minutes=5))
        return self._opened(days, time(12), told, seen, cleared, source='sensor_rule', sensor_event=event, severity='warning',
                            summary='Inflow low')

    def _opened(self, days, clock, told, seen, cleared, **spec):
        alarm = services.open_alarm(at=self.at(days, clock), site=self.bergen, production_department=self.hall, **spec)
        services.queue_many([Notification(alarm=alarm, recipient=person, channel='push', level=level, queued_at=alarm.opened_at)
                             for level, person in enumerate(told)])
        if seen:
            services.acknowledge(alarm, self.desk, at=alarm.opened_at + timedelta(minutes=1))
        if cleared:
            services.clear(alarm, alarm.opened_at + timedelta(minutes=9), 'returned')
        return alarm

    def most(self, user=None, **query):
        """The new look's props of the page, as `user` (the desk) gets them."""
        self.client.force_login(user or self.desk)
        return props_of(self.client.get(reverse('alarms:alarm_list'), {'state': 'most', 'ui': 'next', **query}).content.decode(),
                        'list-page')

    def figures(self, **query):
        return {row['cells']['what']['text']: [row['cells'][key]['text'] for key in FIGURES]
                for row in self.most(**query)['table']['rows']}


class CountTests(TallyWorld):
    def test_each_alarm_is_counted_once_acknowledged_cleared_or_open(self):
        self.water('ph', told=[self.operator], seen=True)                         # seen, and cleared since
        self.water('ph', told=[self.operator, self.manager], seen=True, cleared=False)
        self.water('ph', told=[self.operator], days=2)                            # the system's end, nobody said they saw it
        self.water('ph', days=1, cleared=False)                                    # open, nobody has
        self.water('ph', severity='warning')                                       # the same limit's other rung: its own line
        self.water('ph', point=point_of(self.t2))
        self.sensor(told=[self.manager])
        self.sensor()
        rows = self.most()['table']['rows']
        self.assertEqual([(row['cells']['what']['text'], row['cells']['severity']['chip']['text'],
                           *(row['cells'][key]['text'] for key in FIGURES)) for row in rows][:2],
                         [('pH (NBS scale) · T-01', 'Critical', '4', '2', '1', '1', '4'), (str(self.low), 'Warning', '2', '0', '2', '0', '1')])
        self.assertEqual(len(rows), 4)
        for row in rows:
            opened, *parts = (int(row['cells'][key]['text']) for key in FIGURES[:4])
            self.assertEqual(opened, sum(parts))
        self.assertEqual(rows[0]['cells']['notifications']['sub'], ['to 2 people'])
        self.assertEqual(rows[2]['cells']['notifications']['sub'], ['Nobody to notify'])

    def test_oxygen_in_mg_l_and_in_percent_is_one_line(self):
        self.water('oxygen_mg_l')
        self.water('oxygen_saturation_pct')
        self.water('oxygen_saturation_pct', severity='warning')
        found = tally.counted(self.at(5), self.at(0))
        self.assertEqual([(row.severity, row.opened) for row in found.rows], [('critical', 2), ('warning', 1)])
        self.assertEqual(set(self.figures()), {'Dissolved oxygen · T-01'})

    def test_the_days_are_the_companys_and_the_page_says_which(self):
        self.water('ph', days=4, clock=time(0, 0))
        self.water('ph', days=3, clock=time(23, 59, 59))
        self.water('ph', days=5, clock=time(23, 59, 59))           # the evening before
        self.water('ph', days=2, clock=time(0, 0))                 # the morning after
        day = lambda days: formats.date_format(company_today() - timedelta(days=days), 'd.m.Y')   # noqa: E731
        typed = {'from': day(4), 'to': day(3)}
        self.assertEqual(self.figures(**typed)['pH (NBS scale) · T-01'][0], '2')
        [said] = [notice['text'] for notice in self.most(**typed)['notices'] if notice['key'] == 'counted']
        self.assertIn(f'Alarms counted: 2, opened from {day(4)} 00:00 to {day(2)} 00:00.', said)
        # without days: the last 30, today with them; the first day after the last is the last
        self.water('ph', days=tally.DAYS - 1, clock=time(0, 0))
        self.water('ph', days=tally.DAYS, clock=time(23, 59, 59))
        self.assertEqual(self.figures()['pH (NBS scale) · T-01'][0], '5')
        self.assertEqual(self.figures(**{'from': day(1), 'to': day(4)})['pH (NBS scale) · T-01'][0], '1')
        # more than a year: the first day is moved, and the page says so
        wide = self.most(**{'from': '01.01.2001', 'to': day(0)})
        self.assertIn('A page shows at most 366 days: the first day was moved.', [each['text'] for each in wide['notices']])
        self.assertEqual(wide['toolbar']['filters'][1]['value'], day(tally.MOST_DAYS - 1))

    def test_days_with_no_alarm_say_so(self):
        for look in ('classic', 'next'):
            self.assertContains(self.client.get(reverse('alarms:alarm_list'), {'state': 'most', 'ui': look}),
                                'No alarm opened on these days.')

    def test_as_many_statements_for_many_alarms_as_for_few(self):
        def statements():
            with CaptureQueriesContext(connection) as asked:
                found = tally.counted(self.at(20), self.at(0))
                tally.named(found.rows)
            return len(asked), len(found.rows)
        self.water('ph', told=[self.operator])
        self.sensor(told=[self.operator])
        few, lines = statements()
        for parameter in ('ph', 'temperature_c', 'oxygen_mg_l', 'nh3_n_mg_l', 'co2_mg_l'):
            for point in (self.mid1, point_of(self.t2)):
                for days in (1, 2):
                    self.water(parameter, days=days, point=point, told=[self.operator, self.manager])
        many, more = statements()
        self.assertGreater(more, lines)
        self.assertEqual(many, few)
        self.assertLessEqual(many, 6)


class ShownTests(TallyWorld):
    def setUp(self):
        super().setUp()
        self.water('ph', told=[self.operator, self.operator, self.manager], seen=True)
        self.water('ph', told=[self.operator])
        self.water('oxygen_mg_l', days=2)
        self.sensor(days=1, told=[self.manager])

    def person(self, name, *codenames):
        user = get_user_model().objects.create_user(name, f'{name}@example.com', 'x')
        user.groups.add(role(name, 'view_alarm', *codenames))
        return user

    def leads(self, user=None):
        return {row['cells']['what']['text']: {action['label']: action['href'] for action in row['actions']}
                for row in self.most(user)['table']['rows']}

    def test_both_looks_say_the_same_in_three_languages(self):
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language), one_moment():
                props = self.assert_page_says_all(reverse('alarms:alarm_list'), {'state': 'most'}, language, 'list-page')
                self.assertEqual(len(props['table']['rows']), 3)

    def test_the_page_keeps_its_safety_lines_first_and_the_filter_offers_all_three(self):
        for look in ('classic', 'next'):
            page = self.client.get(reverse('alarms:alarm_list'), {'state': 'most', 'ui': look}).content.decode()
            main = page[page.index('<main'):page.index('</main>')]
            self.assertLess(main.index(f'data-poll="{reverse("alarms:alarm_watch_notice")}"'), main.index('What opens most'))
            self.assertNotIn(reverse('alarms:alarm_list_part'), main)         # a time gone by: it asks for nothing again
            listed = self.client.get(reverse('alarms:alarm_list'), {'ui': look}).content.decode()
            self.assertIn('What opens most', listed)

    def test_names_are_for_who_may_read_the_recipients(self):
        rows = self.most()['table']['rows']
        self.assertEqual(rows[0]['cells']['notifications']['more'], {'summary': 'Who', 'lines': ['Ola: 3', 'Mona: 1']})
        [people] = [notice for notice in self.most()['notices'] if notice['key'] == 'people']
        self.assertEqual((people['text'], people['items']), ('2 people were notified.', ['Ola: 3, about 2 alarms', 'Mona: 2, about 2 alarms']))
        reader = self.person('reader')
        self.client.force_login(reader)
        for look in ('classic', 'next'):
            page = self.client.get(reverse('alarms:alarm_list'), {'state': 'most', 'ui': look}).content.decode()
            self.assertIn('to 2 people', page)
            for name in ('Ola', 'Mona', 'operator'):
                self.assertNotIn(name, page)

    def test_a_line_leads_to_the_rule_or_the_limit_for_who_may_open_it(self):
        limits = reverse('farm:waterlimit_list')
        self.assertEqual(self.leads(), {
            'pH (NBS scale) · T-01': {'Water limits': f'{limits}?parameter=ph'},
            'Dissolved oxygen · T-01': {'Water limits': limits},                # no limit in either unit: the whole list
            str(self.low): {'Alarm rule': reverse('sensors:alarmrule_edit', args=[self.low.pk])}})
        WaterLimit.objects.create(species=self.salmon, parameter='oxygen_saturation_pct', water_type='any', critical_low=60)
        self.assertEqual(self.leads()['Dissolved oxygen · T-01'], {'Water limits': f'{limits}?parameter=oxygen_saturation_pct'})
        WaterLimit.objects.create(species=self.salmon, parameter='oxygen_mg_l', water_type='any', critical_low=6)
        self.assertEqual(self.leads()['Dissolved oxygen · T-01'], {'Water limits': limits})
        self.assertEqual(self.leads(self.person('reader')), {'pH (NBS scale) · T-01': {}, 'Dissolved oxygen · T-01': {}, str(self.low): {}})
        self.assertEqual(self.leads(self.person('tuner', 'view_alarmrule'))[str(self.low)],
                         {'Alarm rule': reverse('sensors:alarmrule_detail', args=[self.low.pk])})

    def test_a_rule_gone_since_is_said_so_and_leads_nowhere(self):
        AlarmRule.all_objects.filter(pk=self.low.pk).update(is_deleted=True, is_active=False)
        [row] = [row for row in self.most()['table']['rows'] if row['cells']['what']['text'] == str(self.low)]
        self.assertEqual((row['cells']['what']['sub'][:2], row['actions']), (['Sensor alarm rule', 'Deleted'], []))


class SealedTests(TestCase):
    """A confidential trial's alarms are in no figure, line, name or total of a person outside it."""

    def page(self, user, look):
        self.client.force_login(user)
        return world.page_text(self.client.get(reverse('alarms:alarm_list'), {'state': 'most', 'ui': look}))

    def test_an_outsiders_page_is_the_same_with_the_trial_as_without_it(self):
        now = timezone.now()
        with mock.patch('django.utils.timezone.now', return_value=now):
            world.build_open(self)
            # a rule of every probe of a quantity, which stands for an open channel and for the trial's alike
            rule = AlarmRule.objects.filter(channel=None, is_active=True).first()
            services.open_alarm(source='water_limit', point=point_of(self.open_tank), parameter='oxygen_mg_l', severity='critical',
                                at=now - timedelta(hours=3), summary='T-01 oxygen low', site=self.site)
            self.quiet(rule, self.open_channel, now - timedelta(hours=4), 'Open probe quiet')
            before = {look: self.page(self.researcher, look) for look in ('classic', 'next')}
            self.assertIn('Alarms counted: 2,', before['classic'])
            world.build_sealed(self)                                        # its alarm is told to its lead
            self.quiet(rule, self.sealed_channel, now - timedelta(minutes=30), 'XQZ probe quiet', self.binding)
            for look, was in before.items():
                with self.subTest(look=look):
                    self.assertEqual(self.page(self.researcher, look), was)
            lead = self.page(self.lead, 'classic')
            self.assertIn('Alarms counted: 4,', lead)
            self.assertIn('XQZ', lead)

    def test_a_probe_that_once_served_the_trial_is_named_by_its_alarm_alone(self):
        """Its alarm about an open place is everyone's (alarms/sealing.py); its rule and its channel are not."""
        world.build_open(self)
        world.build_sealed(self)
        rule = AlarmRule.objects.create(kind='low', severity='warning', channel=self.sealed_channel, threshold=6)
        self.quiet(rule, self.sealed_channel, timezone.now() - timedelta(hours=2), 'Oxygen low in the open hall')
        address = reverse('sensors:alarmrule_edit', args=[rule.pk])
        for look in ('classic', 'next'):
            outside, inside = self.page(self.researcher, look), self.page(self.lead, look)
            self.assertIn('Oxygen low in the open hall', outside)
            self.assertNotIn(address, outside)
            self.assertNotIn('XQZ', outside)
            self.assertIn(address, inside)

    def quiet(self, rule, channel, at, summary, binding=None):
        with sealing.as_viewer(self.boss):
            found = AlarmEvent.objects.create(rule=rule, channel_no=channel.channel_no, binding=binding, opened_at=at)
            services.open_alarm(source='sensor_rule', sensor_event=found, severity='warning', at=at, summary=summary, site=self.site)
