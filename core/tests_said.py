"""What a page tells (docs/design/system/README.md, "What a page tells"): a notice is one sentence over the work with the way to do
something about it, at most two in sight, never a critical one behind the button; what explains a figure stands behind "How it is worked
out" at the foot of what it explains; the server's templates and the islands read the same shapes."""
import ast
import re

from django.conf import settings
from django.template import Context, Template
from django.test import SimpleTestCase

from core import listprops as L

MOST_WORDS = 26                     # of a notice as the code writes it, its figures not counted


def draw(source, **said):
    return re.sub(r'\s+', ' ', Template('{% load readpage %}' + source).render(Context({'UI_NEXT': True, **said})))


class NoticesTests(SimpleTestCase):
    def said(self, *tones):
        return [L.notice(f'k{at}', tone, f'Said {at}.') for at, tone in enumerate(tones)]

    def test_the_worst_is_first_and_all_past_the_second_stand_behind_one_button_with_their_worst_tone(self):
        found = L.over(self.said('warning', 'critical', 'warning', 'warning'))
        self.assertEqual([each['key'] for each in found['notices']], ['k1', 'k0', 'k2', 'k3'])
        self.assertEqual(found['noticesMore'], {'after': 2, 'tone': 'warning', 'label': '2 more warnings'})
        self.assertIsNone(L.over(self.said('warning', 'warning'))['noticesMore'])

    def test_a_critical_one_is_never_behind_the_button(self):
        found = L.over(self.said('critical', 'warning', 'critical', 'critical'))
        self.assertEqual(found['noticesMore'], {'after': 3, 'tone': 'warning', 'label': '1 more warning'})
        drawn = draw('{% notices said most=1 %}', said=self.said('critical', 'warning', 'critical'))
        sight, _details, behind = drawn.partition('<details class="ui-notices-more"')
        self.assertEqual((sight.count('data-tone="critical"'), behind.count('data-tone="critical"')), (2, 0))

    def test_what_it_is_about_stands_in_it_with_the_way_to_each(self):
        said = L.notice('a', 'warning', 'Two lack a target.', link=('/plans/', 'Set target'), more=[('', 'Nowhere')],
                        items=['T-01', ('T-02', '/t/2/')], detail='Counted over 4 days.')
        self.assertEqual(said['links'], [{'href': '/plans/', 'label': 'Set target'}])
        drawn = draw('{% notices said %}', said=[said])
        for text in ('Which (2)', '<li>T-01</li>', '<a href="/t/2/">T-02</a>', 'Counted over 4 days.', '<a href="/plans/">Set target</a>'):
            self.assertIn(text, drawn)
        self.assertEqual(L.notice('a', 'warning', 'x', detail='y')['which']['label'], 'Why')
        self.assertEqual(L.notice('a', 'warning', 'x'), {'key': 'a', 'tone': 'warning', 'text': 'x'})

    def test_a_notice_is_a_warning_or_critical_and_nothing_else(self):
        for tone in ('info', 'neutral', ''):
            with self.assertRaises(ValueError):
                L.notice('a', tone, 'This page is about fish.')

    def test_no_notice_draws_nothing(self):
        self.assertEqual(draw('{% notices said %}', said=[]).strip(), '')
        self.assertEqual(draw('{% notices said %}', said=None).strip(), '')

    def test_every_notice_of_the_program_is_short(self):
        """Its own words, as the code writes them: what is longer goes behind it (`items`, `detail`) or to the foot (`how`)."""
        long = []
        for app in settings.INSTALLED_APPS:
            for path in sorted((settings.BASE_DIR / app).rglob('*.py')) if '.' not in app else ():
                if 'test' in path.name or {'tests', 'migrations'} & set(path.parts):
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if isinstance(node, ast.Call) and ast.unparse(node.func) in ('L.notice', 'listprops.notice') and len(node.args) > 2 \
                            and ast.unparse(node.args[0]) != "'not-sent'":          # the top line's (core/ui.py)
                        for text in ast.walk(node.args[2]):
                            if isinstance(text, ast.Constant) and isinstance(text.value, str) and len(text.value.split()) > MOST_WORDS:
                                long.append(f'{path.name}:{node.lineno}: {text.value}')
        self.assertEqual(long, [])


class HowTests(SimpleTestCase):
    def test_a_column_explains_itself_by_its_name_and_the_parts_follow(self):
        columns = [L.column('fish', 'Fish'), L.column('dead', 'Dead fish', help='Recorded today.')]
        said = L.explained(columns, [L.how('Not counted: cleaner fish.'), None, L.how('', 'Nothing in it')])
        self.assertEqual(said, {'label': 'How it is worked out', 'parts': [
            {'title': 'Dead fish', 'text': 'Recorded today.', 'items': []}, {'title': '', 'text': 'Not counted: cleaner fish.', 'items': []}]})
        self.assertIsNone(L.explained([L.column('fish', 'Fish')]))

    def test_what_explains_no_figure_is_about_the_page(self):
        self.assertEqual(L.explained(parts=[L.how('A plan is a target.', figures=False)])['label'], 'About this page')
        self.assertEqual(L.explained(parts=[L.how('A plan is a target.', figures=False), L.how('Fish times weight.')])['label'],
                         'How it is worked out')

    def test_a_template_says_it_closed_with_its_parts_by_name(self):
        drawn = draw("{% how name|titled:words 'And more.' figures=False %}", name='Shifts', words='Each has a code.')
        self.assertRegex(drawn, r'<details class="ui-how">')
        self.assertNotRegex(drawn, r'<details[^>]* open')
        self.assertIn('About this page', drawn)
        self.assertIn('<dt>Shifts</dt>', drawn)
        self.assertEqual(drawn.count('<dt>'), 1)                     # a part without a name has none
        self.assertEqual(draw("{% how '' %}").strip(), '')


class AtTheServerTests(SimpleTestCase):
    """A warning only an administrator can act on: the way to the Server page for who may open it, whom to tell for anybody else."""

    def test_each_is_told_what_they_can_do(self):
        from unittest import mock
        with mock.patch('core.ui.url_open', return_value='/administration/server/'):
            self.assertEqual(L.at_the_server(None, 'The job is behind.'), ('The job is behind.', ('/administration/server/', 'Server')))
        with mock.patch('core.ui.url_open', return_value=''):
            self.assertEqual(L.at_the_server(None, 'The job is behind.'), ('The job is behind. Tell an administrator.', None))


class EmptyTests(SimpleTestCase):
    """Nothing here: one sentence of what it is and the one button that does something about it."""

    def test_the_button_is_drawn_only_where_there_is_somewhere_to_go(self):
        drawn = draw('{% include "ui/_empty.html" with title="No tasks yet" text="A task is a job with a day." href="/new/" label="New task" add=True %}')
        for text in ('<p class="ui-empty-title">No tasks yet</p>', 'A task is a job with a day.', 'href="/new/"', 'data-variant="primary"'):
            self.assertIn(text, drawn)
        self.assertNotIn('<a', draw('{% include "ui/_empty.html" with title="No tasks yet" label="New task" %}'))
