"""A list's filters behind one button on a phone, and its long introduction after its second line (core/folded.py): the button's
name with the number of filters in force, open when the address sets one, the filters in force in words, in both looks from the
same rule; every list that has filters has the button. How it is drawn at which width is frontend/test/filters.browser.test.ts."""
import json
import re
from html import escape, unescape
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.template import Context, Template
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from core import folded, navigation
from core import listprops as L
from core.test_world import MOMENT, world
from core.testing import FrozenClock, LookPages

BUTTON = re.compile(r'<details class="ui-filters"( open)?><summary class="ui-btn">([^<]*)<')
SAID = re.compile(r'<p class="ui-filters-said">([^<]*)</p>')
COVERED = re.compile(r'<p class="ui-filters-covered">([^<]*)</p>')
# the new look's toolbar where the server draws it (templates/ui/_toolbar.html; the islands' is read from their props)
BAR = re.compile(r'<details class="ui-filters-button"[^>]*>.*?<span class="ui-filters-all">([^<]*)<', re.DOTALL)
CHIP = re.compile(r'<li>(?:<a (?:(?!</a>).)*?</span>([^<]*)<|<span>([^<]*)</span>)', re.DOTALL)
ISLAND = re.compile(r'<script id="[\w-]+" type="application/json">(.*?)</script>', re.DOTALL)
SITES = [('', 'All sites'), ('1', 'North & sea'), ('2', 'South')]


def said(site='', day='', ticked=False):
    """The same three filters as core.listprops names them."""
    return [L.choice('site', 'Site', site, SITES), {**L.day('from', 'From', None), 'value': day}, L.check('voided', 'Show voided', ticked)]


def form(site='', day='', ticked=False):
    """The same three as a page writes them, each label another way pages have, with a search and hidden fields among them."""
    options = ''.join(f'<option value="{value}"{" selected" if value == site and value else ""}>{label.replace("&", "&amp;")}</option>'
                      for value, label in SITES)
    return (f'\n<form method="get" class="toolbar-filter"><input type="hidden" name="q" value="x">'
            f'<input type="search" name="find" value="cod"><label class="sr-only" for="s">Site</label>'
            f'<select id="s" name="site">{options}</select><label>From <input type="text" name="from" value="{day}"></label>'
            f'<label class="check"><input type="checkbox" name="voided" value="1"{" checked" if ticked else ""}> Show voided</label>'
            f'<button type="submit">Filter</button></form>\n<a href="/add/">Add</a>')


def named(covered):
    """The filters a list's words for paper name."""
    return [each.partition(': ')[0] for each in covered.split(' · ')]


class FoldTests(SimpleTestCase):
    def drawn(self, body, address=''):
        return Template('{% load folded %}{% folded_filters %}{{ body|safe }}{% endfolded_filters %}').render(
            Context({'body': body, 'request': RequestFactory().get(f'/?{address}')}))

    def test_a_form_of_the_server_is_read_as_the_islands_filters_are_named(self):
        for each in ({}, {'site': '1'}, {'day': '01.12.2026'}, {'ticked': True}, {'site': '2', 'day': '01.12.2026', 'ticked': True}):
            with self.subTest(each):
                self.assertEqual(folded.in_force(folded.read(form(**each))), folded.in_force(said(**each)))

    def test_what_a_filter_says_is_escaped_in_the_button(self):
        hostile = '<img src=x onerror=alert(1)>"'
        body = ('<form><select name="site" aria-label="Site"><option value="">All</option>'
                f'<option value="1" selected>{escape(hostile)}</option></select></form>')
        drawn = self.drawn(body, 'site=1')
        self.assertEqual(SAID.findall(drawn), [f'Site: {escape(hostile)}'])
        self.assertNotIn('<img', drawn)
        long = '<p class="panel-help">' + escape(hostile + ' words' * 60) + '</p>'
        self.assertNotIn('<img', Template('{% load folded %}{% folded_intro %}{{ body|safe }}{% endfolded_intro %}').render(
            Context({'body': long})))

    def test_the_name_says_how_many_are_in_force_and_the_words_which(self):
        self.assertEqual(folded.filters(said(), {}), {'label': 'Filters', 'open': False, 'said': '', 'covered': 'Site: All sites'})
        self.assertEqual(folded.filters(said('1', ticked=True), {'site': '1', 'voided': '1'}),
                         {'label': 'Filters (2)', 'open': True, 'said': 'Site: North & sea · Show voided', 'covered': 'Site: North & sea · Show voided'})

    def test_paper_is_told_the_first_choice_too_for_it_may_narrow_the_list(self):
        body = ('<form><select name="status" aria-label="Status"><option value="">Open</option><option value="all">All</option></select>'
                '<input type="checkbox" name="voided" value="1" aria-label="Show voided"></form>')
        found = folded.filters(folded.read(body), {})
        self.assertEqual((found['said'], found['covered']), ('', 'Status: Open'))
        self.assertEqual(COVERED.findall(self.drawn(body)), ['Status: Open'])

    def test_it_stands_open_only_for_a_filter_the_address_sets(self):
        # a period the page sets by itself is said, not opened; an empty field, a page's number and a search open nothing
        self.assertEqual(folded.filters(said(day='01.12.2026'), {'site': '', 'page': '2', 'q': 'cod'}),
                         {'label': 'Filters (1)', 'open': False, 'said': 'From: 01.12.2026', 'covered': 'Site: All sites · From: 01.12.2026'})
        self.assertTrue(folded.filters(said(day='01.12.2026'), {'from': '01.12.2026'})['open'])

    def test_a_row_of_links_is_a_filter_of_what_their_addresses_differ_in(self):
        links = ('<div role="group" aria-label="Kind"><a href="?status=active" aria-pressed="false">All</a>'
                 '<a href="?status=active&amp;kind=cage" aria-pressed="true">Cages</a></div>')
        self.assertEqual(folded.in_force(folded.read(links)), [('kind', 'Kind: Cages')])
        self.assertEqual([option['value'] for option in folded.read(links)[0]['options']], ['', 'cage'])

    def test_the_button_stands_in_the_form_and_nothing_else_changes(self):
        body = form('1')
        drawn = self.drawn(body, 'site=1')
        self.assertEqual(BUTTON.findall(drawn), [(' open', 'Filters (1)')])
        self.assertEqual(SAID.findall(drawn), ['Site: North &amp; sea'])
        self.assertLess(drawn.index('<form'), drawn.index('<details'))       # so an Add link after the form is not hidden with it
        self.assertLess(drawn.index('<details'), drawn.index('type="hidden"'))
        without = re.sub(r'<details class="ui-filters".*?</details>|<p class="ui-filters-(?:said|covered)">.*?</p>', '', drawn, flags=re.DOTALL)
        self.assertEqual(''.join(without.split()), ''.join(body.split()))
        self.assertEqual(self.drawn('<p>No filter here</p>'), '<p>No filter here</p>')
        alone = Template('{% load folded %}{% folded_filters %}{{ body|safe }}{% endfolded_filters %}').render(Context({'body': body}))
        self.assertEqual(BUTTON.findall(alone), [('', 'Filters (1)')], 'a part of a page drawn without a request')

    def test_a_long_introduction_keeps_every_word_and_gets_its_button(self):
        def drawn(text):
            return Template('{% load folded %}{% folded_intro %}<p class="panel-help">{{ text|safe }}</p>{% endfolded_intro %}'
                            ).render(Context({'text': text}))
        long, short = 'word ' * 60, 'word ' * 20
        self.assertIn(f'<p class="panel-help">{long}</p><details class="ui-more">', re.sub(r'\n\s*', '', drawn(long)))
        for whole in (short, f'{long}<a href="/">there</a>'):      # a link out of sight would still take the focus
            self.assertEqual(drawn(whole), f'<p class="panel-help">{whole}</p>')
        for tone in ('info', 'neutral'):
            self.assertEqual(L.notice('how', tone, long)['fold'], {'more': 'Read it all', 'less': 'Show less'})
        for kept in (L.notice('a', 'warning', long), L.notice('b', 'info', short), L.notice('c', 'info', long, link=('/', 'There')),
                     L.notice('d', 'info', long, whole=True)):
            self.assertNotIn('fold', kept)

    def test_what_a_form_says_first_is_its_first_sentence_and_the_rest_is_a_press_away(self):
        def drawn(text):
            return Template('{% load folded %}{% parted_intro %}<p class="panel-help">{{ text }}</p>{% endparted_intro %}').render(Context({'text': text}))
        first, rest = 'One row for each batch in a unit with fish.', 'A row left empty records nothing & a hall <b>walked</b> twice is said. ' * 3
        found = drawn(f'{first} {rest}')
        self.assertIn(f'<p class="panel-help">{first}</p><details', found)
        self.assertNotIn('<b>', found)                              # escaped once, as it was
        self.assertEqual(found.count('&lt;b&gt;walked&lt;/b&gt;'), 3)
        self.assertEqual(unescape(re.sub(r'<summary>.*?</summary>|<[^>]+>', ' ', found)).split(), f'{first} {rest}'.split(), 'every word is kept')
        self.assertEqual(drawn(first), f'<p class="panel-help">{first}</p>')
        linked = f'<p class="panel-help">{first} <a href="/">There</a> {rest}</p>'
        self.assertEqual(Template('{% load folded %}{% parted_intro %}{{ body|safe }}{% endparted_intro %}').render(Context({'body': linked})), linked)


class EveryListTests(SimpleTestCase):
    """A form of filters without the button fails here, so a new list has it from its first day."""
    # {template: why its choices stand open on a phone}
    LEFT_OUT = {
        'core/database/_grid.html': 'a table of the database: one choice, its filters are a row of the table',
        'monitoring/monitor.html': 'not a list: what the screen shows and how, set once for a wall',
        'reports/year.html': 'not a list: one site and one year, which its heading names',
    }
    FORM = re.compile(r'<form method="get"(?:(?!</form>).)*?(?:<select|\{% day_input|type="checkbox")', re.DOTALL)

    def test_every_form_of_filters_has_the_button(self):
        bare = set()
        for path in sorted((settings.BASE_DIR / 'templates').rglob('*.html')):
            name, text = path.relative_to(settings.BASE_DIR / 'templates').as_posix(), path.read_text(encoding='utf-8')
            if 'extends "crud/list.html"' in text:      # around its block `filters` in the shared page
                text = re.sub(r'\{% block filters %\}.*?\{% endblock', '', text, flags=re.DOTALL)
            text = re.sub(r'\{% folded_filters %\}.*?\{% endfolded_filters %\}|\{% list_bar .*?\{% endlist_bar %\}', '', text, flags=re.DOTALL)
            if self.FORM.search(text):
                bare.add(name)
        self.assertEqual(bare, set(self.LEFT_OUT))

    def test_every_islands_toolbar_is_made_in_one_place(self):
        made = {path.relative_to(settings.BASE_DIR).as_posix() for path in Path(settings.BASE_DIR).glob('*/**/*.py')
                if 'tests' not in path.as_posix() and "'submit': _('Apply')" in path.read_text(encoding='utf-8')}
        self.assertEqual(made, {'core/listprops.py'})


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class BothLooksTests(FrozenClock, LookPages, TestCase):
    """On the test world's pages: the two looks name the same number of filters and say the same of them, the classic one opening its
    button for one that is set, the new one with a chip that takes it off."""
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.signed_in = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.signed_in, Client())

    def setUp(self):
        self.client.force_login(self.signed_in)

    def buttons(self, address, query=None, language='en'):
        """((whether there is a button, whether it stands open, its name, the filters said, what the list covers),
        the filters) of each look."""
        old, new = self.look_pages(address, query, language)
        found = []
        for page in (old, new):
            main = page[page.index('<main'):page.index('</main>')]
            toolbars = [data['toolbar'] for data in map(json.loads, ISLAND.findall(main)) if data.get('toolbar')]
            if toolbars and toolbars[0]['filters']:
                # a filter in force is a chip, in sight whether the button is open or not; one the address sets can be taken off
                fold, = (each['fold'] for each in toolbars)
                found.append((True, any(chip['href'] for chip in fold['chips']), fold['label'], ' · '.join(chip['label'] for chip in fold['chips']), fold['covered']))
            elif page is new and (drawn := BAR.findall(main)):
                label, = drawn
                chips = ''.join(re.findall(r'<ul class="ui-in-force">.*?</ul>', main, re.DOTALL))
                found.append((True, 'href=' in chips, label, unescape(' · '.join(one or other for one, other in CHIP.findall(chips.replace('ui-in-force-clear', '')))),
                              unescape(''.join(COVERED.findall(main)))))
            elif drawn := BUTTON.findall(main):
                (is_open, label), = drawn
                found.append((True, bool(is_open), label, unescape(''.join(SAID.findall(main))), unescape(''.join(COVERED.findall(main)))))
            else:
                found.append((False, False, '', '', ''))
        main = old[old.index('<main'):old.index('</main>')]
        body = main[main.index('<details class="ui-filters"'):] if found[0][0] else ''
        return found, folded.read(body[:body.index('</form>')] if '</form>' in body else body)

    def test_every_page_of_the_menu_has_the_same_button_in_both_looks_and_opens_it_for_a_filter_set(self):
        pages = sorted({entry.url() for entry in navigation.entries()} | {
            reverse('inventory:storage') + '?tab=movements', reverse('inventory:storage') + '?tab=stock'})
        self.assertGreater(len(pages), 40)
        folds = 0
        for page in pages:
            address, _mark, tab = page.partition('?')
            query = dict([tab.split('=')]) if tab else {}
            with self.subTest(page=page):
                (old, new), controls = self.buttons(address, query)
                if not controls:        # the classic page has no filters (Bindings has them in the new look alone)
                    self.assertFalse(old[0], page)
                    continue
                self.assertEqual(old[:4], new[:4], page)
                self.assertEqual(named(old[4]), named(new[4]), page)        # "Fish: All" and "Fish: Stocked and empty"
                folds += 1
                self.assertFalse(old[1], 'nothing is set by the address')
                self.assertTrue(old[4] or all(each['kind'] != 'select' for each in controls), 'what it covers, for paper')
                pressed = next(({each['name']: option['value']} for each in controls if each['kind'] == 'select' and each['name']
                                for option in reversed(each['options'][1:]) if option['value'] and option['value'] != each['value']), None)
                if pressed is None:
                    continue
                (old, new), _controls = self.buttons(address, {**query, **pressed})
                self.assertEqual((*old[:4], named(old[4])), (*new[:4], named(new[4])), (page, pressed))
                self.assertTrue(old[1], f'{page}: {pressed} is set and hidden')
                self.assertTrue(old[3], f'{page}: {pressed} is set and not said')
        self.assertGreater(folds, 25)

    def test_the_button_speaks_the_persons_language(self):
        for language, name, one in (('en', 'Filters', 'Filters (1)'), ('nb', 'Filtre', 'Filtre (1)'), ('tr', 'Filtreler', 'Filtreler (1)')):
            with self.subTest(language=language), translation.override(language):
                (old, new), _controls = self.buttons(reverse('inventory:storage'), {'tab': 'movements'}, language)
                self.assertEqual((old[2], new[2]), (name, name))
                (old, new), _controls = self.buttons(reverse('inventory:storage'), {'tab': 'movements', 'voided': '1'}, language)
                self.assertEqual((old[2], new[2]), (one, one))
