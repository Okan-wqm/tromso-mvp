"""The page characterisation (core/pagesays.py): what it reads from an old page, and what it counts as carried by a
new page's payload."""
from datetime import datetime, timezone as utc
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.utils import translation
from django.utils.translation import gettext

from .pagesays import ANEW, clock_held, says, unsaid
from .testing import FrozenClock, StartedClock, one_moment

OLD = """<html><body><nav><a href="/menu/">Menu</a></nav>
<main class="content"><h1>Storage locations</h1>
<script>var x = "never said";</script>
<table><tr><th>Location</th><th>On hand now</th></tr>
<tr><td><a href="/storage-locations/1/">Feed store 1</a> <span>FS-01</span></td><td>920 kg<span>1 lot</span></td></tr>
<tr><td>Silo 2</td><td>0</td></tr><tr><td>Silo 3</td><td>0</td></tr></table>
<form><input type="search" name="q" placeholder="Search storage locations"><input type="hidden" name="csrf" value="t">
</form></main><footer>Not content</footer></body></html>"""


class SaysTests(FrozenClock, SimpleTestCase):
    NOW = datetime(2026, 11, 28, 7, 58, tzinfo=utc.utc)          # (unsaid asks for a held clock)

    def test_only_the_main_is_read_its_runs_links_and_controls_never_scripts_or_hidden_fields(self):
        items = says(OLD)
        self.assertIn(('text', 'Storage locations'), items)
        self.assertIn(('href', '/storage-locations/1/'), items)
        self.assertIn(('control', 'q'), items)
        self.assertIn(('text', 'Search storage locations'), items)
        self.assertIn(('text', '920 kg'), items)
        self.assertIn(('text', '1 lot'), items)
        for absent in ('Menu', '/menu/', 'never said', 'Not content', 'csrf'):
            self.assertNotIn(absent, [value for _kind, value in items])

    def test_the_frames_own_lines_about_the_page_are_not_its_content(self):
        frame = ('<div class="flash-list" id="page-old" hidden data-stale="Not updated since %s"><p>You are signed out. '
                 '<a href="/login/">Sign in</a></p><p>Opened on another day<br>. <a href="">Load it again</a></p></div>')
        page = OLD.replace('<h1>', f'{frame}<h1>')
        self.assertNotEqual(page, OLD)
        self.assertEqual(says(page), says(OLD))              # and all that follows it is still read
        self.assertIn('id="page-old"', (Path(settings.BASE_DIR) / 'templates' / 'app_base.html').read_text(encoding='utf-8'))

    def test_a_payload_carrying_every_fact_leaves_nothing_unsaid(self):
        payload = {'title': 'Storage locations', 'search': {'name': 'q', 'placeholder': 'Search storage locations'},
                   'columns': ['Location', 'On hand now'],
                   'rows': [{'name': 'Feed store 1', 'code': 'FS-01', 'url': '/storage-locations/1/',
                             'onHand': '920 kg', 'lots': '1 lot'},
                            {'name': 'Silo 2', 'onHand': '0'}, {'name': 'Silo 3', 'onHand': '0'}]}
        self.assertEqual(unsaid(OLD, payload), [])

    def test_the_state_of_the_alarms_is_carried_by_the_line_at_the_top_only_while_that_line_says_it(self):
        old = '<main><p class="notice" data-alarm-state>NOT checked</p><p>Tank 1</p></main>'
        page = '<div>{}</div><main><p>Tank 1</p></main>'
        self.assertEqual(unsaid(old, {}, new_html=page.format('<a data-strip="watch">Not checked</a>')), [])
        self.assertEqual(unsaid(old, {}, new_html=page.format('')), [('text', 'NOT checked')])

    def test_the_way_back_to_the_list_is_carried_by_a_trail_that_leads_to_the_same_list(self):
        old = '<main><p>Tank 1</p><a class="button button-ghost" href="/tanks/" data-modal-close>All tanks</a></main>'
        page = '<nav>{}</nav><main><p>Tank 1</p></main>'
        self.assertEqual(unsaid(old, {}, new_html=page.format('<a class="ui-way-here" href="/tanks/">Tanks</a>')), [])
        for trail in ('<a class="ui-way-here" href="/feeds/">Feeds</a>', '<span class="ui-way-here">Tanks</span>'):
            self.assertEqual(unsaid(old, {}, new_html=page.format(trail)), [('href', '/tanks/'), ('text', 'All tanks')])

    def test_a_lists_filters_are_carried_by_a_toolbar_that_sends_them_and_has_a_chip_for_each_in_force(self):
        old = ('<main><form><button type="submit" class="ui-btn">Filtrer</button></form>'
               '<p class="ui-filters-said">Unit: TT-01 · Hall A · Open only</p><button type="submit">Void</button></main>')
        line, void = ('text', 'Unit: TT-01 · Hall A · Open only'), ('text', 'Void')

        def page(*chips, submit='Apply'):
            return {'toolbar': {'submit': submit, 'fold': {'chips': [{'label': each} for each in chips]}}}
        self.assertEqual(unsaid(old, page('Unit: TT-01 · Hall A', 'Open only')), [void])       # another button is another matter
        self.assertEqual(unsaid(old, page('Open only')), [line, void])
        self.assertEqual(unsaid(old, page('Unit: TT-01 · Hall A', 'Open only', submit='')), [('text', 'Filtrer'), line, void])
        self.assertEqual(unsaid(old, {}), [('text', 'Filtrer'), line, void])

        # one the server draws
        from django.template.loader import render_to_string

        def drawn(*chips):
            fold = {'label': 'Filters', 'rest': None, 'takeOff': 'Take off', 'chips': [{'label': each, 'href': href} for each, href in chips]}
            return f"<main>{render_to_string('ui/_toolbar.html', {'form': '', 'fold': fold})}</main>"
        self.assertEqual(unsaid(old, {}, new_html=drawn(('Unit: TT-01 · Hall A', '?'), ('Open only', None))), [void])
        self.assertEqual(unsaid(old, {}, new_html=drawn(('Open only', '?'))), [line, void])

    def test_a_dropped_column_link_or_repeated_figure_is_unsaid(self):
        payload = {'title': 'Storage locations', 'search': {'name': 'q', 'placeholder': 'Search storage locations'},
                   'columns': ['Location'],
                   'rows': [{'name': 'Feed store 1', 'code': 'FS-01', 'onHand': '920 kg', 'lots': '1 lot'},
                            {'name': 'Silo 2', 'onHand': '0'}, {'name': 'Silo 3'}]}
        self.assertEqual(unsaid(OLD, payload),
                         [('text', 'On hand now'), ('href', '/storage-locations/1/'), ('text', '0')])

    def test_a_paragraph_said_anew_counts_only_while_the_page_carries_all_that_says_it_now(self):
        old = ('<main><p>A draft.</p><p>A recurring task plans its tasks up to 14 days ahead; they are on the <a href="/tasks/">Tasks</a> '
               'page. Changing or pausing it plans the tasks from today on that nobody has touched again; the others stay as they '
               'are.</p></main>')
        kept = ['A draft.', '/tasks/', 'Tasks']
        self.assertEqual(unsaid(old, [*kept, 'How far ahead', 'When it is changed or paused']), [])
        self.assertEqual([value[:25] for _kind, value in unsaid(old, [*kept, 'How far ahead'])],
                         ['A recurring task plans it', 'page. Changing or pausing'])
        with translation.override('tr'):
            said = gettext('The withdrawal is the product’s, as its SPC states it per species, in degree-days, days or both, with your own '
                           'safety margin on top; nothing is filled in for you. A treatment counts it from its last day, on the water '
                           'temperature of the fish’s units (Operations › Treatments). Fish of a species with no withdrawal recorded are '
                           'held with an unknown end, for the days and at least the degree-days set in Platform settings (180 days '
                           'and 500 degree-days unless changed) after the course’s last day; then they are free.')
            names = [gettext(each) for each in ANEW['The withdrawal is the product’s, as its SPC']]
        self.assertFalse(said.startswith('The withdrawal'), 'the catalogue has it in Turkish')
        self.assertEqual(unsaid(f'<main><p>{said}</p></main>', names), [])
        self.assertEqual(len(unsaid(f'<main><p>{said}</p></main>', names[:-1])), 1)          # (the first name stands in the last, in Turkish)

    def test_a_figures_unit_said_beside_its_box_is_carried_by_the_label_that_ends_with_it_and_by_no_other(self):
        page = '<main><label>pH <span>(m)</span></label><input name="box"></main>'
        field = {'name': 'box', 'label': 'pH (m)', 'unit': 'm'}
        self.assertEqual(unsaid(page, {'fields': [field]}), [])
        self.assertEqual(unsaid(page, {'fields': [{**field, 'unit': ''}]}), [('text', 'pH'), ('text', '(m)')])
        self.assertEqual(unsaid(page + page.replace('box', 'again'), {'fields': [field, {'name': 'again'}]}), [('text', 'pH'), ('text', '(m)')])

    def test_a_bare_figure_is_never_found_inside_a_longer_text(self):
        old = '<main><p>3</p><p>kg on hand</p></main>'
        self.assertEqual(unsaid(old, {'note': '3 kg on hand, 13 lots'}), [('text', '3')])

    def test_an_ignored_text_is_left_out_by_name(self):
        self.assertEqual(unsaid('<main><p>Filter</p></main>', {}, ignore={'Filter'}), [])

    def test_the_new_pages_own_markup_around_its_island_counts_too(self):
        old = '<main><h1>Overview</h1><p>2</p></main>'
        self.assertEqual(unsaid(old, {'figure': '2'}), [('text', 'Overview')])
        self.assertEqual(unsaid(old, {'figure': '2'}, new_html='<main><h1>Overview</h1><div data-island="x"></div></main>'), [])

    def test_a_run_of_only_punctuation_is_layout_not_a_fact(self):
        old = '<main><p>by admin <span>·</span> 24.11.2026</p><p><del>14</del> <span>→</span> <ins>31</ins></p></main>'
        self.assertEqual([value for _kind, value in says(old)], ['by admin', '24.11.2026', '14', '31'])

    def test_a_value_cell_holding_only_a_mark_says_a_fact(self):
        old = '<main><table><tr><td>Silo 2</td><td>—</td></tr></table><dl><dt>Area</dt><dd>–</dd></dl></main>'
        self.assertEqual([value for _kind, value in says(old)], ['Silo 2', '—', 'Area', '–'])
        self.assertEqual(unsaid(old, {'name': 'Silo 2', 'area': 'Area'}), [('text', '—'), ('text', '–')])
        self.assertEqual(unsaid(old, {'name': 'Silo 2', 'cover': '—', 'area': 'Area', 'value': '–'}), [])

    def test_a_group_of_boxes_is_one_control_carried_not_counted(self):
        old = '<main><input type="checkbox" name="topics" value="1"><input type="checkbox" name="topics" value="2"></main>'
        self.assertEqual(unsaid(old, {'name': 'topics'}), [])
        self.assertEqual(unsaid(old, {'name': 'other'}), [('control', 'topics'), ('control', 'topics')])

    def test_a_layout_repeat_named_once_must_be_said_once_at_least(self):
        old = '<main><button>Who</button><h3>Who</h3></main>'
        self.assertEqual(unsaid(old, {'tabs': ['Who']}), [('text', 'Who')])            # counted: said twice, carried once
        self.assertEqual(unsaid(old, {'tabs': ['Who']}, once={'Who'}), [])
        self.assertEqual(unsaid(old, {'tabs': ['When']}, once={'Who'}), [('text', 'Who'), ('text', 'Who')])

    def test_a_control_is_carried_by_a_widgets_name_never_by_a_key_of_the_json(self):
        """Review recheck: a control named like a key of the payload ("name", "kind") is not carried by that key."""
        old = '<main><input name="name"><input name="kind"></main>'
        self.assertEqual(unsaid(old, {'widget': {'name': 'title', 'kind': 'text'}}), [('control', 'name'), ('control', 'kind')])
        self.assertEqual(unsaid(old, {'fields': [{'widget': {'name': 'name'}}, {'widget': {'name': 'kind'}}]}), [])
        self.assertEqual(unsaid(old, {}, new_html='<main><input name="name"><input name="kind"></main>'), [])

    def test_a_fact_said_another_way_by_design_is_carried_by_its_declared_words(self):
        """A duration in minutes on the old page, in hours and minutes on the new one (core.durations): declared, held."""
        old = '<main><dt>Standard week (minutes)</dt><dd>2250</dd></main>'
        new = {'label': 'Standard week', 'value': '37 h 30 min'}
        self.assertEqual(unsaid(old, new), [('text', 'Standard week (minutes)'), ('text', '2250')])
        declared = {'2250': '37 h 30 min', 'Standard week (minutes)': 'Standard week'}
        self.assertEqual(unsaid(old, new, said_as=declared), [])
        self.assertEqual(unsaid(old, {'label': 'Standard week', 'value': '37 h'}, said_as=declared), [('text', '2250')])


    def test_a_paragraph_is_carried_when_each_of_its_sentences_is_said_somewhere(self):
        old = '<main><p>2 units are critical. 1 unit has no open alarm. As it was at 23.11.2026 13:42.</p></main>'
        new = {'text': '2 units are critical. 1 unit has no open alarm.', 'why': 'As it was at 23.11.2026 13:42.'}
        self.assertEqual(unsaid(old, new), [])
        for lost in ('why', 'text'):                        # one sentence lost, or another moment: the whole is not said
            self.assertEqual(len(unsaid(old, {**new, lost: 'As it was at 23.11.2026 13:41.'})), 1, lost)
        self.assertEqual(len(unsaid('<main><p>It is late. Act now.</p></main>', {'a': 'It is late.', 'b': 'Act now.'})), 1)


class HeldClockTests(SimpleTestCase):
    """unsaid compares two renders, so it asks for a clock that stands still (CI runs 46062378753, 46117946195: two
    looks on either side of a minute's edge said two different times)."""

    def test_unsaid_refuses_a_moving_clock_and_takes_a_held_one(self):
        self.assertFalse(clock_held())
        with self.assertRaisesMessage(AssertionError, 'with the clock held'):
            unsaid(OLD, {})
        with one_moment():
            self.assertTrue(clock_held())
            self.assertEqual(unsaid('<main><p>Silo 2</p></main>', {'name': 'Silo 2'}), [])
        self.assertFalse(clock_held())


class RunningClockTests(StartedClock, SimpleTestCase):
    NOW = datetime(2026, 11, 28, 7, 58, tzinfo=utc.utc)

    def test_a_clock_that_runs_on_is_not_held(self):
        self.assertFalse(clock_held())
