"""The outline of a page, as a screen reader gives it: its headings never skip a level, on a page and in a dialog alike
(core/templatetags/headings.py), and no two of its landmarks have one name. Read from the HTML the server draws, of every page of the
menu and of every tab's list, new, edit, read and delete pages on THE test world; what an island draws is held by
frontend/islands/ui/ui.test.tsx and, on the pages kept for it, by axe in frontend/test/structure.pages.ts."""
from collections import Counter
from html.parser import HTMLParser

from django.contrib.auth import get_user_model
from django.template import Context, Template
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from core import navigation
from core.crud import Resource
from core.test_world import MOMENT, feeding_ops_world, harvest_ops_world, health_ops_world, record_of, world
from core.testing import FrozenClock

LANDMARKS = {'nav': 'navigation', 'section': 'region', 'aside': 'complementary'}
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}


class Outline(HTMLParser):
    """The headings of a page in order, (level, words), and its named landmarks, (role, name)."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.headings, self.found, self.named, self.open = [], [], {}, []
        self.feed(html)
        self.landmarks = [(role, label or ' '.join(' '.join(self.named.get(each, '') for each in by.split()).split()))
                          for role, label, by in self.found]

    def handle_starttag(self, tag, attrs):
        said = dict(attrs)
        role = said.get('role') or LANDMARKS.get(tag)
        if role in LANDMARKS.values() and (said.get('aria-label') or said.get('aria-labelledby')):
            self.found.append((role, said.get('aria-label') or '', said.get('aria-labelledby') or ''))
        if tag in VOID:
            return
        level = int(tag[1]) if len(tag) == 2 and tag[0] == 'h' and tag[1].isdigit() else None
        if level:
            self.headings.append([level, ''])
        self.open.append((tag, said.get('id'), self.headings[-1] if level else None))
        if said.get('id'):
            self.named[said['id']] = ''

    def handle_endtag(self, tag):
        while self.open and self.open.pop()[0] != tag:
            pass

    def handle_data(self, data):
        for _tag, name, heading in self.open:
            if name:
                self.named[name] += data
            if heading:
                heading[1] += data

    def skipped(self, first):
        """The headings more than one level below the one before them; the page's own name is level `first`."""
        above, found = first - 1, []
        for level, words in self.headings:
            if level > above + 1:
                found.append(f'h{above} > h{level} {" ".join(words.split())}')
            above = level
        return found

    def twice(self):
        return sorted(f'{role} {name}' for (role, name), count in Counter(self.landmarks).items() if count > 1 and name)


class HeadingTests(SimpleTestCase):
    def drawn(self, source, **context):
        return Template('{% load headings %}' + source).render(Context(context))

    def test_a_part_is_one_level_under_the_page_or_the_dialog(self):
        part = '{% heading "panel-title" id="section-" of=key %}{{ words }}{% endheading %}'
        self.assertEqual(self.drawn(part, base_template='app_base.html', key='a', words='<b>'),
                         '<h2 class="panel-title as-h3" id="section-a">&lt;b&gt;</h2>')
        self.assertEqual(self.drawn(part, base_template='modal_base.html', words='W'), '<h3 class="panel-title" id="section-">W</h3>')
        self.assertEqual(self.drawn('{% heading "" sub=1 %}W{% endheading %}', base_template='app_base.html'), '<h3>W</h3>')

    def test_a_part_asked_for_alone_reads_the_request(self):
        for headers, level in (({}, 2), ({'X-Modal': '1'}, 3)):
            with self.subTest(headers):
                html = self.drawn('{% heading "x" %}W{% endheading %}', request=RequestFactory().get('/', headers=headers))
                self.assertTrue(html.startswith(f'<h{level} '), html)

    def test_the_outline_sees_a_skipped_level_and_a_name_used_twice(self):
        page = Outline('<h1>P</h1><nav aria-label="A"></nav><section aria-labelledby="t"><h3 id="t">T <i>x</i></h3><div role="region" aria-label="T x"></div></section>'
                       '<nav aria-label="B"></nav><div role="group" aria-label="A"></div>')
        self.assertEqual((page.skipped(1), page.twice()), (['h1 > h3 T x'], ['region T x']))


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class EveryPageTests(FrozenClock, TestCase):
    NOW = MOMENT
    maxDiff = None      # which pages, and what on each

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())
        feeding_ops_world(cls.admin)
        health_ops_world(cls.admin)
        harvest_ops_world(cls.admin)

    def pages(self):
        yield from sorted({entry.url() for entry in navigation.entries()})
        for resource in Resource.registry:
            record = record_of(resource)
            for action in ('create', 'edit', 'detail', 'delete'):
                try:
                    yield reverse(resource.url_name(action), args=[] if action == 'create' else [record.pk] if record else ['none'])
                except NoReverseMatch:
                    continue

    def test_no_page_and_no_dialog_skips_a_level_or_names_two_landmarks_alike(self):
        self.client.force_login(self.admin)
        found, seen = {}, Counter()
        for address in dict.fromkeys(self.pages()):
            for look, headers in (('classic', {}), ('next', {}), ('classic', {'X-Modal': '1'})):
                response = self.client.get(address, {'ui': look}, headers=headers)
                if response.status_code != 200 or 'text/html' not in response.get('Content-Type', ''):
                    continue
                dialog = bool(headers) and response.content.lstrip().startswith(b'<div class="modal-head">')
                if headers and not dialog:
                    continue
                page = Outline(response.content.decode())
                seen['dialog' if dialog else look] += 1
                if problems := page.skipped(2 if dialog else 1) + page.twice():
                    found[f'{address} ({"dialog" if dialog else look})'] = problems
        self.assertEqual(found, {})
        self.assertGreater(seen['classic'], 150)
        self.assertGreater(seen['next'], 150)
        self.assertGreater(seen['dialog'], 60)
