"""Today & attendance, Team overview and Shift planning settings in the new look (hr.views.today behind ?ui=next): drawn by the server with the design system's classes,
so the one poll draws its board again (hr.views.today_board answers in the look the page is in). Held to the classic page
(core.pagesays) on the test world (core/test_world.py), its clock pinned, in three languages and under both mounts; the
stacked bar's parts are the board's own tiles and add up to Planned today; no style attribute and no dialog link."""
import json
import re
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from core import stack
from core.pagesays import unsaid

PAGES = ('hr:today', 'hr:production_today')
MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-company-manifest.json')


def week_days_said(days):
    """A week's days, said by the classic page as "Mon" and "23.11." (or "Mon 23.11.") and by the new look on one line as
    the weekday and dd.mm.yyyy, "Mon 23.11.2026" (core.dates.weekday_day; declared to core.pagesays.unsaid, the same day
    said another way)."""
    from django.template.defaultfilters import date

    from core.dates import weekday_day
    found = {}
    for day in days:
        new = weekday_day(day)
        found.update({date(day, 'D'): new, date(day, 'MONTH_DAY_FORMAT'): new, f"{date(day, 'D')} {date(day, 'MONTH_DAY_FORMAT')}": new})
    return found


def said_another_way(name, response):
    """What a new-look HR page says another way by design, declared for core.pagesays.unsaid: the durations in hours and
    minutes (core.durations) where the classic page says minutes, their labels without the unit, and the week's days on
    one line. Worked out from the page's own context, in the language active now."""
    from django.utils.translation import gettext as _

    from core.durations import hours_said, minutes_said, said_as
    from hr.models import SchedulingSettings
    if name == 'hr:schedulingsettings_list':
        limits = SchedulingSettings.get()
        return said_as([
            (_('Standard week (minutes)'), _('Standard week')), (limits.standard_week_minutes, minutes_said(limits.standard_week_minutes)),
            (_('Minimum rest between shifts (minutes)'), _('Minimum rest between shifts')),
            (limits.min_rest_minutes, minutes_said(limits.min_rest_minutes)),
            (_('Longest working day (minutes)'), _('Longest working day')), (limits.max_day_minutes, minutes_said(limits.max_day_minutes)),
            (_('Shortest weekly rest (minutes)'), _('Shortest weekly rest')),
            (limits.min_weekly_rest_minutes, minutes_said(limits.min_weekly_rest_minutes)),
            (_('A break is needed in a shift longer than (minutes)'), _('A break is needed in a shift longer than')),
            (limits.break_after_minutes, minutes_said(limits.break_after_minutes)),
            (_('A longer break is needed from (minutes of work)'), _('A longer break is needed from')),
            (limits.long_day_minutes, minutes_said(limits.long_day_minutes)),
            (_('The longer break (minutes)'), _('The longer break')), (limits.long_break_minutes, minutes_said(limits.long_break_minutes)),
            (_('Punch window (minutes)'), _('Punch window')), (limits.punch_window_minutes, minutes_said(limits.punch_window_minutes)),
            (_('Absent after (minutes)'), _('Absent after')), (limits.absent_after_minutes, minutes_said(limits.absent_after_minutes)),
            (_('A clock-in counts as forgotten after (hours)'), _('A clock-in counts as forgotten after')),
            (limits.forgotten_after_hours, minutes_said(limits.forgotten_after_hours * 60))])
    overview = response.context['overview']
    return {**week_days_said(overview.week.days), **said_as(
        [(_('Against the standard week (min)'), _('Against the standard week'))]
        + [(f"{'+' if row.over else ''}{row.over_minutes}", hours_said(row.over_minutes, signed=True)) for row in overview.rows])}


def props_of(html, name):
    found = re.search(r'<script id="island-' + name + r'-1" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(found.group(1)) if found else None


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'], ISLANDS_MANIFEST=MANIFEST)
class TodayNextTests(TestCase):
    def setUp(self):
        from core.test_world import MOMENT, world
        clock = mock.patch('django.utils.timezone.now', return_value=MOMENT)
        clock.start()
        self.addCleanup(clock.stop)
        self.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(self.admin)
        self.client.force_login(self.admin)

    def test_the_new_page_says_everything_the_classic_page_says_in_three_languages_and_both_mounts(self):
        for name in PAGES:
            for language in ('en', 'nb', 'tr'):
                with self.subTest(page=name, language=language):
                    self.client.cookies['django_language'] = language
                    old = self.client.get(reverse(name), {'ui': 'classic'}).content.decode()
                    new = self.client.get(reverse(name), {'ui': 'next'}).content.decode()
                    self.assertIn('class="ui-stack"', new)
                    self.assertNotIn('class="tiles"', new)
                    self.assertEqual(unsaid(old, {}, new_html=new), [])
                    main = new[new.index('<main'):new.index('</main>')]
                    self.assertIsNone(re.search(r'\sstyle=', main), 'no style attribute: the policy refuses it')
                    self.assertIsNone(re.search(r'\sdata-modal[\s>=]', main), 'no link opens the classic dialog')

    def test_the_team_overview_and_the_scheduling_settings_say_all_their_classic_pages_say(self):
        for name in ('hr:overview', 'hr:production_overview', 'hr:schedulingsettings_list'):
            for language in ('en', 'nb', 'tr'):
                with self.subTest(page=name, language=language):
                    self.client.cookies['django_language'] = language
                    old = self.client.get(reverse(name), {'ui': 'classic'}).content.decode()
                    response = self.client.get(reverse(name), {'ui': 'next'})
                    new = response.content.decode()
                    self.assertIn('class="ui-plates"', new)
                    # the declaration is worked out in the page's language after the request: a request made inside
                    # translation.override leaves the test's language behind it, and the words came out in English
                    with translation.override(language):
                        declared = said_another_way(name, response=response)
                    self.assertEqual(unsaid(old, {}, new_html=new, said_as=declared), [])
                    main = new[new.index('<main'):new.index('</main>')]
                    self.assertIsNone(re.search(r'\sstyle=', main))
                    self.assertIsNone(re.search(r'\sdata-modal[\s>=]', main))

    def test_the_organisation_chart_island_says_all_the_classic_chart_says(self):
        for name in ('hr:orgchart', 'hr:production_orgchart'):
            for language in ('en', 'nb', 'tr'):
                with self.subTest(page=name, language=language):
                    self.client.cookies['django_language'] = language
                    old = self.client.get(reverse(name), {'ui': 'classic'}).content.decode()
                    new = self.client.get(reverse(name), {'ui': 'next'}).content.decode()
                    props = props_of(new, 'org-chart')
                    self.assertIsNotNone(props)
                    self.assertTrue(props['nodes'])
                    self.assertEqual(unsaid(old, props, new_html=new), [])

    def test_the_shift_schedule_island_says_all_the_classic_schedule_says(self):
        for name in ('hr:shiftassignment_list', 'hr:production_shiftassignment_list'):
            for language in ('en', 'nb', 'tr'):
                with self.subTest(page=name, language=language):
                    self.client.cookies['django_language'] = language
                    old = self.client.get(reverse(name), {'ui': 'classic'}).content.decode()
                    response = self.client.get(reverse(name), {'ui': 'next'})
                    new = response.content.decode()
                    props = props_of(new, 'roster')
                    self.assertIsNotNone(props)
                    self.assertTrue(props['grid']['rows'])
                    with translation.override(language):
                        declared = week_days_said(response.context['week'].days)
                    self.assertEqual(unsaid(old, props, new_html=new, said_as=declared), [])

    def test_the_paint_posts_what_the_servers_batch_route_takes(self):
        from hr.models import Employee, Shift, ShiftAssignment
        props = props_of(self.client.get(reverse('hr:production_shiftassignment_list'), {'ui': 'next'}).content.decode(), 'roster')
        paint = props['grid']['paint']
        second = Employee.objects.get(employee_number='E-9002')
        row = next(row for row in props['grid']['rows'] if row['key'] == str(second.pk))
        empty = next(cell['key'] for cell in row['cells'] if cell['key'] and cell['add'])
        shift = Shift.objects.get(code='TD')
        self.assertIn({'value': str(shift.pk), 'label': 'TD', 'title': 'Test day shift', 'kind': 'shift', 'tone': shift.tone},
                      paint['choices'])
        response = self.client.post(paint['action'], {'csrfmiddlewaretoken': paint['csrfToken'], 'next': paint['next'],
                                                      'shift': str(shift.pk), 'cells': [empty]})
        self.assertEqual(response.status_code, 302)
        day = empty.split(':', 1)[1]
        self.assertEqual(ShiftAssignment.objects.get(employee=second, day=day).shift, shift)

    def test_the_polled_board_answers_in_the_look_of_the_page(self):
        self.client.get(reverse('hr:today'), {'ui': 'next'})                  # the cookie keeps the look
        board = self.client.get(reverse('hr:today_board')).content.decode()
        self.assertIn('class="ui-stack"', board)
        self.client.get(reverse('hr:today'), {'ui': 'classic'})
        board = self.client.get(reverse('hr:today_board')).content.decode()
        self.assertNotIn('ui-stack', board)
        self.assertIn('class="tiles"', board)

    def test_the_stacked_bar_is_the_boards_own_tiles_and_adds_up_to_planned_today(self):
        response = self.client.get(reverse('hr:today'), {'ui': 'next'})
        board, bar = response.context['board'], response.context['planned_stack']
        self.assertEqual(bar['total'], board.planned)
        # the bar's parts are the board's own tiles: the four always said, any other when someone is in it
        self.assertEqual({part['key']: part['value'] for part in bar['parts']},
                         {tile.key: tile.count for tile in board.tiles
                          if tile.count or tile.key in ('here', 'not_in', 'absent', 'on_leave')})


class StackTests(TestCase):
    def test_the_parts_are_laid_out_on_the_whole_and_a_zero_draws_nothing(self):
        found = stack.stack('Planned today', [stack.part('a', 'Here now', 3, 'ok'), stack.part('b', 'Absent', 0, 'critical'),
                                              stack.part('c', 'On leave', 2, 'note')])
        self.assertEqual(found['total'], 5)
        self.assertEqual([(each['key'], each['x'], each['value']) for each in found['segments']], [('a', 0, 3), ('c', 3, 2)])
        self.assertEqual(found['said'], 'Planned today. Here now 3, Absent 0, On leave 2')
        with self.assertRaises(ValueError):
            stack.part('d', 'Odd', 1, 'purple')


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class TodayRosterTests(TestCase):
    """Review N3: the test world plans today's roster (core/test_world.py roster_world), one person in each planned state:
    the new board says every state, and its stacked bar's parts are the board's own tiles and add up to Planned today."""

    def setUp(self):
        from core.test_world import MOMENT, world
        clock = mock.patch('django.utils.timezone.now', return_value=MOMENT)
        clock.start()
        self.addCleanup(clock.stop)
        self.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(self.admin)
        self.client.force_login(self.admin)

    def test_every_planned_state_is_on_the_board_and_the_bar_adds_up(self):
        response = self.client.get(reverse('hr:production_today'), {'ui': 'next'})
        board, bar = response.context['board'], response.context['planned_stack']
        states = {row.employee.last_name: row.state for row in board.rows if row.employee.first_name == 'Test'}
        for last, state in (('Upcoming', 'upcoming'), ('Present', 'present'), ('Late', 'late'), ('Waiting', 'not_in'),
                            ('Absent', 'absent'), ('Away', 'on_leave'), ('Done', 'done')):
            self.assertEqual(states.get(last), state, last)
        self.assertGreaterEqual(board.planned, 7)
        self.assertEqual(bar['total'], board.planned)
        parts = {part['key']: part['value'] for part in bar['parts']}
        self.assertEqual(parts, {tile.key: tile.count for tile in board.tiles
                                 if tile.count or tile.key in ('here', 'not_in', 'absent', 'on_leave')})
        self.assertEqual((parts['upcoming'], parts['here'], parts['not_in'], parts['on_leave'], parts['done']), (1, 2, 1, 1, 1))
        self.assertGreaterEqual(parts['absent'], 1)

    def test_who_went_home_is_finished_not_carried_out_as_a_task(self):
        for language, done, carried_out in (('nb', 'Ferdig', 'Utført'), ('tr', 'Bitirdi', 'Tamamlandı')):
            self.client.cookies['django_language'] = language
            for look in ('classic', 'next'):
                with self.subTest(language=language, look=look):
                    page = self.client.get(reverse('hr:production_today'), {'ui': look})
                    self.assertContains(page, done)
                    self.assertNotContains(page, carried_out)

    def test_the_planned_board_says_everything_the_classic_board_says_in_three_languages(self):
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language):
                self.client.cookies['django_language'] = language
                old = self.client.get(reverse('hr:production_today'), {'ui': 'classic'}).content.decode()
                new = self.client.get(reverse('hr:production_today'), {'ui': 'next'}).content.decode()
                self.assertIn('ui-stack-seg', new)                       # a bar with parts, not the empty one
                self.assertEqual(unsaid(old, {}, new_html=new), [])


class DurationsSaidTests(TestCase):
    """core.durations, the one way the new look says a duration, in each language."""

    def test_hours_and_minutes_and_a_signed_difference(self):
        from core.durations import hours_said, minutes_said
        self.assertEqual([minutes_said(value) for value in (2250, 660, 120, 30, 0, 960)],
                         ['37 h 30 min', '11 h', '2 h', '30 min', '0 min', '16 h'])
        self.assertEqual([hours_said(value, signed=True) for value in (600, -2250, -450, 0)], ['+10 h', '−37.5 h', '−7.5 h', '0 h'])
        with translation.override('nb'):
            from django.utils.translation import gettext as _
            self.assertEqual(hours_said(-450, signed=True), '−' + _('%(hours)s h') % {'hours': '7,5'})   # its comma, its unit
        with translation.override('tr'):
            self.assertEqual(minutes_said(2250), _tr_said())

    def test_a_weeks_day_header_is_the_weekday_and_the_date_in_each_language(self):
        from datetime import date

        from django.template import Context, Template

        from core.dates import weekday_day
        monday = date(2026, 11, 23)
        for language, said in (('en', 'Mon 23.11.2026'), ('nb', 'man 23.11.2026'), ('tr', 'Pzt 23.11.2026')):
            with translation.override(language):
                self.assertEqual(weekday_day(monday), said)
                self.assertEqual(Template('{% load dates %}{{ day|weekday_day }}').render(Context({'day': monday})), said)
        self.assertEqual(weekday_day(None), '')


def _tr_said():
    """Turkish "37 sa 30 dk" as its catalog says it (its own words for h and min)."""
    from django.utils.translation import gettext as _
    return _('%(hours)s h %(minutes)s min') % {'hours': '37', 'minutes': '30'}
