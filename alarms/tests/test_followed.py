"""The alarm list asks for itself again while somebody has it open (alarms.views.alarm_list_part, core/followed.py; the
browser's half: frontend/test/followed.browser.test.ts): the same list, at the page and the filter it stands on and in the
look it was drawn in, from when it is, and each open critical for a screen reader; what is only the page's stands still. What
it reads beside ten years of alarms is counted in test_open_alarms.py."""
import re
from html import unescape
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test.html import Element, parse_html
from django.urls import reverse

from core.island_props import props_of
from farm.tests.helpers import role

from .. import read, services
from ..models import Alarm
from . import AlarmsCase
from .test_open_alarms import OpenWorld

LOOKS = ('classic', 'next')


def address(page, part):
    """Where the page asks for its list again."""
    return unescape(re.search(rf'data-poll="({re.escape(reverse(part))}[^"]*)"', page.content.decode()).group(1))


def followed(element):
    """The page's element that asks for itself again."""
    for child in element.children:
        if isinstance(child, Element):
            if dict(child.attributes).get('class') == 'followed':
                return child
            if (found := followed(child)) is not None:
                return found
    return None


def keys(element):
    """The keys of an element's children, in their order; every child must have one, or the browser draws all anew."""
    found = [dict(child.attributes).get('data-key') for child in element.children if isinstance(child, Element)]
    assert all(found), element
    return found


class FollowedListTests(OpenWorld, AlarmsCase):
    def setUp(self):
        super().setUp()
        self.desk = get_user_model().objects.create_user('desk', 'desk@example.com', 'x')
        self.desk.groups.add(role('Alarm desk', 'view_alarm', 'change_alarm'))
        self.client.force_login(self.desk)

    def page(self, look, **query):
        page = self.client.get(reverse('alarms:alarm_list'), {'ui': look, **query})
        return page, address(page, 'alarms:alarm_list_part')

    def part(self, url):
        answer = self.client.get(url, headers={'X-Poll': '1'})
        self.assertEqual(answer.status_code, 200)
        return answer

    def shown(self, answer, look):
        """The alarms of a part's answer, in the look it must be in."""
        html = answer.content.decode()
        if look == 'classic':
            self.assertNotIn('island-list-page-answer', html)
            return [int(pk) for pk in re.findall(r'<tr data-key="(\d+)">', html)]
        self.assertNotIn('<table', html)
        block = re.search(r'<script id="island-list-page-answer" type="application/json">(.*?)</script>', html, re.S)
        return [int(pk) for pk in re.findall(r'"key": "(\d+)", "status"', block.group(1))]

    def test_it_asks_for_the_page_and_the_filter_it_stands_on_in_its_own_look(self):
        made = [self.open(f'alarm{number}') for number in range(5)]
        services.clear(made[0], self.now, 'returned')
        order = [alarm.pk for alarm in read.listing('all')]
        with mock.patch('alarms.views.PAGE_SIZE', 2):
            for look, other in zip(LOOKS, reversed(LOOKS), strict=True):
                with self.subTest(look=look):
                    page, url = self.page(look, state='all', page=2)
                    asked = parse_qs(urlsplit(url).query)
                    self.assertEqual((asked['state'], asked['page'], asked['look']), (['all'], ['2'], [look]))
                    self.assertNotIn('ui', asked)
                    self.client.cookies['ui'] = other           # another tab changed the look: this page is still this one
                    answer = self.part(url)
                    self.assertEqual(self.shown(answer, look), order[2:4])
                    self.assertNotIn('ui', answer.cookies)
                    self.assertEqual(answer.headers['X-Poll-Next'], url)
                    self.assertEqual(answer.headers['Cache-Control'], 'no-store')
                    if look == 'next':
                        kept = props_of(page.content.decode(), 'list-page')['toolbar']['keep']
                        self.assertEqual([each for each in kept if each['name'] in ('look', 'counted')], [])
                        self.assertNotIn('counted', re.search(r'"keep": \[[^\]]*\]', answer.content.decode()).group(0))
                    self.client.cookies.pop('ui')

    def test_an_answer_brings_the_new_alarm_and_says_a_critical_one_whatever_the_page_shows(self):
        old = self.open('old')
        with mock.patch('alarms.views.PAGE_SIZE', 1):
            for look in LOOKS:
                with self.subTest(look=look):
                    first, url = self.page(look)
                    _second, later = self.page(look, page=2)
                    self.assertNotContains(first, 'New critical alarm')       # nothing is new on a page just opened
                    self.assertNotContains(first, 'data-say')
                    new, minor = self.open(f'new {look}'), self.open(f'minor {look}', 'warning')
                    self.assertEqual(self.shown(self.part(url), look), [minor.pk])
                    for each in (url, later):
                        html = self.part(each).content.decode()
                        self.assertIn(f'<li data-key="{new.pk}" data-say>New critical alarm: new {look}</li>', html)
                        self.assertIn(f'<li data-key="{old.pk}" data-say>', html)     # there before: its key is known
                        self.assertNotIn(f'<li data-key="{minor.pk}"', html)
                    for alarm in (new, minor):
                        services.clear(alarm, self.now, 'returned')

    def test_the_page_and_its_answer_have_the_same_parts_and_what_stands_still_is_empty_in_it(self):
        """frontend/poll.ts puts an answer in place by key: a part without one, or missing, would take the page's own."""
        from ..models import AlarmWorkerStatus
        AlarmWorkerStatus.objects.create(name='alarms', state='running', host='alarms-1', started_at=self.now,
                                         heartbeat_at=self.now, last_pass_at=self.now, last_ok_pass_at=self.now,
                                         last_send_at=self.now, stale_after_seconds=90)
        for number in range(3):
            self.open(f'one kind {number}')
        for look in LOOKS:
            for state in ('open', 'all'):
                with self.subTest(look=look, state=state), mock.patch('alarms.views.PAGE_SIZE', 2):
                    page, url = self.page(look, state=state)
                    html = page.content.decode()
                    drawn = followed(parse_html(html[html.index('<main'):html.index('</main>') + 7]))
                    answer = parse_html(f'<div>{self.part(url).content.decode()}</div>')
                    self.assertEqual([key for key in keys(answer) if key != 'props'], keys(drawn))
                    self.assertIn('worker', keys(drawn))
                    for child in answer.children:
                        if 'data-poll-keep' in dict(child.attributes):
                            self.assertEqual(child.children, [], child)

    def test_the_list_empties_and_fills(self):
        for look in LOOKS:
            with self.subTest(look=look):
                page, url = self.page(look)
                self.assertContains(page, 'No alarm is open.')
                alarm = self.open(f'one {look}')
                self.assertEqual(self.shown(self.part(url), look), [alarm.pk])
                services.clear(alarm, self.now, 'returned')
                self.assertContains(self.part(url), 'No alarm is open.')

    def test_asking_again_never_reads_the_water_of_every_unit(self):
        """The units of the Monitoring screen are read for the page and dated there (alarms.views.units_note)."""
        self.sample(5.5)
        page, url = self.page('classic')
        self.assertRegex(page.content.decode(), r'On the Monitoring screen: .*As it was at \d\d\.\d\d\.\d{4} \d\d:\d\d\.')
        with mock.patch('alarms.read.attention') as every_unit:
            self.assertNotContains(self.part(url), 'On the Monitoring screen')
        every_unit.assert_not_called()          # (units_note takes an error for "cannot be read": it would not be seen)

    def test_the_part_needs_the_right_of_the_page(self):
        url = self.page('classic')[1]
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(url).status_code, 403)


class ListedTests(OpenWorld, AlarmsCase):
    """alarms.read.Listed: the rows of `listing` in its order, page by page, and how many there are."""

    def setUp(self):
        super().setUp()
        made = [self.open(f'alarm{number}') for number in range(7)]
        for alarm in (made[1], made[3], made[4], made[6]):
            services.clear(alarm, self.now, 'returned')

    def test_its_pages_are_the_listings_rows_in_its_order(self):
        for state in ('open', 'all'):
            whole = list(read.listing(state))
            for size in (1, 2, 5, 10):
                with self.subTest(state=state, size=size):
                    pages = [read.Listed(state)[start:start + size] for start in range(0, len(whole) + size, size)]
                    self.assertEqual([alarm.pk for page in pages for alarm in page], [alarm.pk for alarm in whole])
                    self.assertEqual(read.Listed(state).count(), len(whole))
        found = read.Listed('all')[0:1][0]
        self.assertEqual((found.is_cleared, found.notifications_count, found.snoozed_until), (False, 0, None))

    def test_what_it_counted_is_counted_once_and_only_what_it_signed_is_believed(self):
        with mock.patch('alarms.read.SETTLED', 2):
            first = read.Listed('all')
            total = first.count()
            self.assertEqual(total, Alarm.objects.count())
            self.open('one more')
            after = read.Listed('all', first.counted)
            self.assertEqual((after.count(), after.counted), (total + 1, first.counted))
            upto = first.counted.split('.')[0]
            signed = read.Listed._signed(upto, 500)                        # believed: this is what it goes by
            self.assertEqual(read.Listed('all', signed).count(), 500 + Alarm.objects.filter(pk__gt=upto).count())
            for typed in (f'{upto}.500.0000000000000000', f'{upto}.500', '²..', 'x', f'{upto}.-1.a'):
                self.assertEqual(read.Listed('all', typed).count(), total + 1, typed)
            with mock.patch('core.sealing.reach_key', return_value='somebody else'):
                self.assertEqual(read.Listed('all', signed).count(), total + 1)
