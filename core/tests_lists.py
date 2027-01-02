"""What every list of the new look does alike (core/listprops.py, core/query.py Sorting, core/templatetags/folded.py): a cell says one value
and one line, what must be seen at once is never folded, a phone's card holds a few values, the toolbar's chips take a filter off, a count says
what is filtered away, and a list is sorted by what it names and by nothing else. How it is drawn is frontend/test/cards.browser.test.ts."""
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, User
from django.db import models
from django.http import QueryDict
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from core import crud, folded, query
from core import listprops as L
from core.island_props import props_of
from core.test_world import MOMENT, world
from core.testing import FrozenClock


def sorting(asked, values):
    return query.Sorting(RequestFactory().get('/list/', {'sort': asked, 'site': '7', 'page': '3'} if asked else {'site': '7'}), values)


class CellTests(SimpleTestCase):
    """One value and one line: what does not fit goes to the fold-out, and nothing is lost on the way."""

    def test_the_items_past_one_line_are_kept_for_the_fold_out(self):
        short, long = L.cell('TT-01', sub=['Hall A', 'North']), L.cell('TT-01', sub=['A hall with a long name', 'A site with a long name', 'third'])
        self.assertNotIn('keep', short)
        self.assertEqual((long['sub'], long['keep']), (['A hall with a long name', 'A site with a long name', 'third'], 1))
        self.assertEqual(L.cell('1', sub=['a', '', None, 'b'], keep=0), {**L.cell('1', sub=['a', 'b'], keep=0)})

    def test_prose_is_cut_at_a_word_and_kept_whole(self):
        text = 'The fish were moved to the outer cages because the water of the inner ones was too warm for a week. ' * 3
        cell = L.cell(text, cut=True)
        self.assertEqual(cell['whole'], text)
        self.assertLess(len(cell['text']), len(text) / 2)
        self.assertTrue(text.startswith(cell['text'].rstrip('…')))
        self.assertNotIn('whole', L.cell('A short note.', cut=True))

    def test_nothing_is_cut_that_its_list_does_not_call_prose(self):
        text = 'Other species: 7 days; Atlantic salmon: 150 degree-days + 12.5 % for the days before, 169 degree-days in all'
        for kept in (L.cell(text), L.cell(alert=L.chip('hold', text)), L.cell(chip=L.chip('critical', text))):
            self.assertNotIn('whole', kept)
            self.assertIn(text, [kept['text'], *((kept.get(part) or {}).get('text') for part in ('alert', 'chip'))])

    def table(self, cells, columns=None, **said):
        columns = columns or [L.column(key, key.title()) for key in cells]
        return L.table('A list', columns, [L.row('1', cells)], **said)

    def test_a_phones_card_has_a_few_values_and_all_that_must_be_seen(self):
        cells = {key: L.cell(key) for key in 'abcdefgh'}
        cells['g'] = L.cell('4.1', chip=L.chip('critical', '4.1'))
        cells['h'] = L.cell('x', alert=L.chip('warning', 'Not checked'))
        cells['b'] = L.cell('–')
        row, = self.table(cells)['rows']
        seen = [key for key in cells if key not in row['later']]
        self.assertLessEqual({'a', 'g', 'h'}, set(seen))
        self.assertIn('b', row['later'], 'a dash is no value')
        self.assertIn('f', row['later'])
        for kind in ('stale', 'hold'):
            cells['f'] = L.cell('x', chips=[L.chip(kind, 'said')])
            self.assertNotIn('f', self.table(cells)['rows'][0]['later'], kind)

    def test_a_folded_column_comes_back_when_it_says_something_to_be_seen(self):
        columns = [L.column('unit', 'Unit'), L.column('why', 'Why', folded=True)]
        quiet = self.table({'unit': L.cell('A'), 'why': L.cell('By the plan')}, columns)
        self.assertTrue(quiet['columns'][1]['folded'])
        loud = self.table({'unit': L.cell('A'), 'why': L.cell(chip=L.chip('critical', 'No plan'))}, columns)
        self.assertNotIn('folded', loud['columns'][1])

    def test_room_goes_to_the_longest_words(self):
        words = L.cell('Reported to the authority on the second day of the month')
        table = self.table({'name': L.cell('A'), 'short': L.cell('b'), 'long': words, 'narrow': words},
                           [L.column('name', 'Name'), L.column('short', 'Short'), L.column('long', 'Long'), L.column('narrow', 'Narrow', wide=False)])
        self.assertEqual({each['key']: each.get('wide') for each in table['columns']}, {'name': None, 'short': None, 'long': 'long', 'narrow': None})


class CountTests(SimpleTestCase):
    def test_what_is_filtered_away_is_never_unsaid(self):
        self.assertEqual(L.counted(6, 6), {'text': '6 in all', 'left': False})
        self.assertEqual(L.counted(2, 6), {'text': 'Showing 2 of 6 (4 filtered away)', 'left': True})
        self.assertEqual(L.counted(6, 6, 'Open: 6'), {'text': 'Open: 6', 'left': False})
        self.assertEqual(L.counted(2, 6, 'Open: 2'), {'text': 'Open: 2 · 4 filtered away', 'left': True})


class ToolbarTests(SimpleTestCase):
    SITES = [('', 'All sites'), ('1', 'North'), ('2', 'South')]

    def filters(self, site='', voided=False, **said):
        return folded.often([L.choice('site', 'Site', site, self.SITES), L.choice('kind', 'Kind', '', [('', 'All'), ('a', 'A')]),
                             L.choice('role', 'Role', '', [('', 'All'), ('b', 'B')]), L.check('voided', 'Show voided', voided)])

    def test_the_first_two_choices_stand_in_the_line_and_the_rest_behind_the_button(self):
        self.assertEqual([each['name'] for each in self.filters() if each['often']], ['site', 'kind'])
        few = folded.often([L.choice('site', 'Site', '', self.SITES), L.check('voided', 'Show voided', False)])
        self.assertTrue(all(each['often'] for each in few))
        named = folded.often([{**each, 'often': each['name'] == 'voided'} for each in self.filters()])
        self.assertEqual([each['name'] for each in named if each['often']], ['voided'])

    def test_each_chip_takes_its_own_filter_off_and_clear_takes_all(self):
        address = QueryDict('site=1&voided=1&tab=mine&q=cod&page=4&ui=next&sort=-name')
        said = folded.toolbar(self.filters('1', True), address, {'name': 'q', 'value': 'cod', 'label': 'Search'})
        self.assertEqual([(chip['label'], chip['href']) for chip in said['chips']], [
            ('Search: cod', '?site=1&voided=1&tab=mine&sort=-name'), ('Site: North', '?voided=1&tab=mine&q=cod&sort=-name'),
            ('Show voided', '?site=1&tab=mine&q=cod&sort=-name')])
        self.assertEqual(said['clear']['href'], '?tab=mine&sort=-name')
        self.assertEqual((said['label'], said['rest']), ('Filters (2)', 'Filters (1)'), 'the hidden ones say how many of them are in force')

    def test_what_the_page_sets_by_itself_is_said_and_not_taken_off(self):
        said = folded.toolbar(self.filters('1'), QueryDict(''))
        self.assertEqual([(chip['label'], chip['href']) for chip in said['chips']], [('Site: North', None)])
        self.assertIsNone(said['clear'])
        self.assertIsNone(folded.toolbar([], QueryDict('')))


class ServerTwinTests(SimpleTestCase):
    """The lists the server draws have the islands' toolbar, heads and actions (templates/ui/_toolbar.html, _sort_head.html, _row_actions.html)."""
    FORM = ('<form method="get" class="x"><input type="hidden" name="tab" value="mine"><input type="search" name="q" value="cod">'
            '<label><span>Site</span><select name="site"><option value="">All sites</option><option value="1" selected>North &amp; sea</option></select></label>'
            '<label><span>Kind</span><select name="kind"><option value="">All</option><option value="a">A</option></select></label>'
            '<label class="check"><input type="checkbox" name="voided" value="1"><span>Show voided</span></label></form>')

    def drawn(self, source, **said):
        request = RequestFactory().get('/list/?site=1&q=cod&tab=mine')
        return Template('{% load folded %}' + source).render(Context({'request': request, 'form': self.FORM, **said}))

    def test_a_form_becomes_the_toolbar_and_loses_nothing(self):
        drawn = self.drawn('{% list_bar often="kind voided" count=count %}{{ form|safe }}{% endlist_bar %}', count=L.counted(2, 5))
        for control in ('name="tab"', 'name="q"', 'name="site"', 'name="kind"', 'name="voided"'):
            self.assertEqual(drawn.count(control), 1, control)
        self.assertIn('Showing 2 of 5 (3 filtered away)', drawn)
        self.assertIn('href="?q=cod&amp;tab=mine"', drawn)        # the chip that takes the site off
        self.assertIn('Site: North &amp; sea', drawn)
        before, _behind, after = drawn.partition('ui-filters')
        self.assertIn('data-often', drawn)
        self.assertEqual(drawn.count(' data-often>'), 2)
        self.assertNotIn('<script', drawn)

    def test_a_head_says_which_way_it_is_sorted_and_what_pressing_it_does(self):
        source = '{% sort_head sorting "due" "Due" %}{% sort_head sorting "title" "Title" %}{% sort_head sorting "plain" "Plain" %}'
        drawn = self.drawn(source, sorting=sorting('due', {'due': 'due', 'title': 'title'}))
        self.assertEqual(drawn.count('aria-sort="ascending"'), 1)
        self.assertIn('href="?site=7&amp;sort=-due"', drawn)
        self.assertIn('href="?site=7&amp;sort=title"', drawn)
        self.assertEqual(drawn.count('<a '), 2)

    def test_a_rows_actions_are_one_word_and_one_menu_with_what_deletes_last(self):
        actions = [L.link('/edit/', 'Edit', 'pencil'), L.link('/delete/', 'Delete', 'trash', danger=True),
                   L.link('/record/', 'Record', 'plus', labelled=True), L.link('/more/', 'Show', 'search')]
        drawn = self.drawn('{% row_actions actions name "9" %}', actions=actions, name='Net <1>')
        order = [drawn.index(each) for each in ('/record/', '/edit/', '/more/', '/delete/')]
        self.assertEqual(order, sorted(order))
        self.assertIn('Net &lt;1&gt;', drawn)
        self.assertNotIn('Net <1>', drawn)
        self.assertEqual(self.drawn('{% row_actions actions "Net" "9" %}', actions=[]).strip(), '')


class SortingTests(TestCase):
    """`?sort=`: only by what the list names, ties in the list's own order, none last whichever way."""

    @classmethod
    def setUpTestData(cls):
        for name, last in (('b', 'Two'), ('a', 'Two'), ('c', 'One'), ('d', '')):
            User.objects.create(username=name, last_name=last)
        cls.rows = User.objects.order_by('-username').annotate(named=models.functions.NullIf('last_name', models.Value('')))

    def names(self, asked, rows=None, values=None):
        found = sorting(asked, values or {'name': 'named', 'user': 'username'}).applied(self.rows if rows is None else rows)
        return ''.join(each.username for each in found)

    def test_up_down_ties_and_none(self):
        self.assertEqual(self.names('name'), 'cbad')
        self.assertEqual(self.names('-name'), 'bacd')
        self.assertEqual(self.names('-name', rows=list(self.rows)), 'bacd', 'a list that is no queryset goes the same way')
        self.assertEqual(self.names('name', rows=list(self.rows)), 'cbad')
        self.assertEqual(self.names('name', values={'name': ('last_name', 'username')}), 'dcab')

    def test_the_address_names_no_other_field(self):
        for asked in ('password', '-password', 'name__len', '--name', '', 'named', '?'):
            with self.subTest(asked):
                self.assertEqual(self.names(asked), 'dcba')
                self.assertEqual(sorting(asked, {'name': 'named'}).kept, {})

    def test_a_field_of_choices_goes_by_their_order(self):
        from tasks.models import Task
        values = [value for value, _label in Task._meta.get_field('status').flatchoices]
        self.assertNotEqual(values, sorted(values), 'the letters would tell nothing here')
        rows = [SimpleNamespace(_meta=Task._meta, status=value, username=str(at)) for at, value in enumerate(values)]
        self.assertEqual(self.names('status', rows=rows[::-1], values={'status': 'status'}), ''.join(each.username for each in rows))

    def test_the_head_goes_up_down_and_back_and_drops_the_page(self):
        values = {'name': 'named'}
        said = [sorting(asked, values).head('name') for asked in ('', 'name', '-name')]
        self.assertEqual([each['href'] for each in said], ['?site=7&sort=name', '?site=7&sort=-name', '?site=7'])
        self.assertEqual([each['direction'] for each in said], [None, 'ascending', 'descending'])
        self.assertIsNone(sorting('', values).head('other'))
        self.assertEqual(sorting('-name', values).kept, {'sort': '-name'})

    def test_a_phone_has_the_same_as_a_choice(self):
        said = sorting('-name', {'name': 'named'}).choice([L.column('name', 'Name'), L.column('other', 'Other')])
        self.assertEqual((said['name'], said['value']), ('sort', '-name'))
        self.assertEqual([each['value'] for each in said['options']], ['', 'name', '-name'])
        self.assertIsNone(sorting('', {}).choice([L.column('name', 'Name')]))


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class EveryListTests(FrozenClock, TestCase):
    """Every tab, on the test world: each column it says it sorts by, both ways; and the main action in the page's head."""
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.signed_in = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.signed_in, cls.client_class())

    def setUp(self):
        self.client.force_login(self.signed_in)

    def tabs(self):
        for tab in crud.Resource.registry:
            try:
                yield tab, reverse(tab.url_name('list'))
            except NoReverseMatch:
                continue

    def rows(self, address):
        props = props_of(self.client.get(address, {'ui': 'next'}).content.decode(), 'list-page')
        return sorted(row['key'] for row in props['table']['rows'])

    def test_each_list_is_sorted_by_each_column_it_names_and_says_so(self):
        """One way for each column, turn about: that the other way is the same the other way round is SortingTests'."""
        sorts = rows = 0
        for tab, address in self.tabs():
            plain = self.rows(address) if tab.list_rows is not None and tab.list_sorts else []
            for key in tab.list_sorts:
                asked, way = ((key, 'ascending'), (f'-{key}', 'descending'))[sorts % 2]
                sorts += 1
                with self.subTest(tab=tab.__name__, sort=asked):
                    page = self.client.get(address, {'ui': 'next', 'sort': asked})
                    self.assertEqual(page.status_code, 200)
                    drawn = page.content.decode()
                    if tab.list_rows is None:
                        self.assertTrue(f'aria-sort="{way}"' in drawn or '<tbody' not in drawn)
                        continue
                    props = props_of(drawn, 'list-page')
                    self.assertEqual(sorted(row['key'] for row in props['table']['rows']), plain, 'the same rows, in another order')
                    self.assertEqual([column['sort']['direction'] for column in props['table']['columns'] if column['key'] == key], [way])
                    rows += len(plain)
        self.assertGreater(sorts, 100)
        self.assertGreater(rows, 100)

    def test_a_list_says_how_many_there_are(self):
        said = 0
        for tab, address in self.tabs():
            if tab.list_rows is None:
                continue
            with self.subTest(tab=tab.__name__):
                props = props_of(self.client.get(address, {'ui': 'next'}).content.decode(), 'list-page')
                self.assertTrue(props['toolbar']['count']['text'])
                self.assertNotIn('add', props['toolbar'])
                said += 1
        self.assertGreater(said, 30)

    def test_a_person_without_the_right_to_add_has_no_main_action(self):
        reader = User.objects.create_user('few.rights', 'few@example.com', 'x')
        group = Group.objects.create(name='Readers of tanks')
        from farm.tests.helpers import role
        reader.groups.add(role('Tank reader', 'view_tank'), group)
        for user, there in ((self.signed_in, True), (reader, False)):
            self.client.force_login(user)
            props = props_of(self.client.get(reverse('farm:tank_list'), {'ui': 'next'}).content.decode(), 'list-page')
            self.assertEqual(bool(props['head']['main']), there)
