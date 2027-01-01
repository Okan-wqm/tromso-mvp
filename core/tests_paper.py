"""A page on paper, as the server prints it: the line that says whose figures these are, when the page was drawn and who
printed it (core/templatetags/paper.py), what a list covers in words, and the parts to act in left off (templates/…,
`ui-screen-only`, `paper=False`). Every page of the menu is kept in both looks for frontend/test/paper.pages.ts, which
prints them in a browser: no table wider than its sheet."""
import re
from datetime import UTC, datetime
from html import unescape

from django.contrib.auth import get_user_model
from django.template import Context, Engine, Template
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core import navigation
from core.island_props import keep_page
from core.test_world import MOMENT, feeding_ops_world, harvest_ops_world, health_ops_world, world
from core.testing import FrozenClock, LookPages

LINE = re.compile(r'<p class="ui-paper-only paper-line" data-paper-line>(.*?)</p>', re.DOTALL)


def said(page):
    """The words of the page's own line, the one it must have."""
    line, = LINE.findall(page)
    return unescape(re.sub(r'<[^>]+>', '', line))


class PaperLineTests(SimpleTestCase):
    def line(self, user=None, **context):
        return said(Template('{% load paper %}{% paper_line at %}').render(Context({'user': user, 'at': None, **context})))

    @override_settings(COMPANY_NAME='Test & Farm AS', COMPANY_TIME_ZONE='Europe/Oslo')
    def test_it_says_the_company_the_moment_on_the_companys_clock_and_the_person(self):
        person = get_user_model()(username='test.person', first_name='Test', last_name='<Person>')
        at = datetime(2026, 11, 23, 23, 30, tzinfo=UTC)
        self.assertEqual(self.line(person, at=at), 'Test & Farm AS · As the system showed it on 24.11.2026 00:30 (Europe/Oslo) · Printed by Test <Person>')

    @override_settings(COMPANY_NAME='')
    def test_what_is_not_known_is_left_out(self):
        self.assertRegex(self.line(), r'^As the system showed it on \d\d\.\d\d\.\d{4} \d\d:\d\d \([\w/]+\)$')


class PlateTests(SimpleTestCase):
    def test_a_part_to_act_in_is_left_off_paper_in_both_looks(self):
        template = Engine.get_default().from_string('{% load readpage %}{% plate "Read" %}a{% endplate %}{% plate "Act" paper=False %}b{% endplate %}'
                                                    '{% plate paper=False %}c{% endplate %}')
        for look in (True, False):
            with self.subTest(next=look):
                sections = re.findall(r'<section class="([^"]*)"', template.render(Context({'UI_NEXT': look})))
                self.assertEqual(['ui-screen-only' in each.split() for each in sections], [False, True, True])


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'], COMPANY_NAME='Test Farm AS')
class PagesTests(FrozenClock, LookPages, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.signed_in = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.signed_in, Client())
        feeding_ops_world(cls.signed_in)
        health_ops_world(cls.signed_in)
        harvest_ops_world(cls.signed_in)

    def setUp(self):
        self.client.force_login(self.signed_in)

    def test_every_page_of_the_menu_says_whose_and_how_old_its_paper_is(self):
        """Kept in Turkish, whose words are the longest, for the browser test (.build/island-props/paper-<look>-<page>.html)."""
        pages = sorted({entry.url() for entry in navigation.entries()} | {
            reverse('inventory:storage') + '?tab=movements', reverse('reports:outside_duties')})
        self.assertGreater(len(pages), 40)
        for page in pages:
            address, _mark, tab = page.partition('?')
            drawn = self.look_pages(address, dict([tab.split('=')]) if tab else {}, 'tr')
            for look, html in zip(('classic', 'next'), drawn, strict=True):
                with self.subTest(page=page, look=look):
                    self.assertRegex(said(html), r'^Test Farm AS · .*23\.11\.2026 \d\d:42 .*test\.admin')
                    self.assertLess(html.index('data-paper-line'), html.index('<div class="shell">'), 'beside the shell: an open panel hides what is in it')
                    keep_page(f'paper-{look}-{re.sub(r"[^a-z0-9]+", "-", page.strip("/")) or "home"}', html)

    def test_a_list_says_on_paper_what_it_covers(self):
        pages = self.look_pages(reverse('farm:tank_list'))
        for look, html in zip(('classic', 'next'), pages, strict=True):
            with self.subTest(look):
                self.assertRegex(html, r'(?:class="ui-filters-covered">|"covered": ")Site: All sites')
