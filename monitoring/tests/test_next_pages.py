"""Operations › Monitoring screen in the new look (`?ui=next`), on THE test world (core/test_world.py: `world` and
`monitoring_world`, a unit in every state a card can be in) with the clock at its MOMENT, through the real views:

- the cards SAY in the new look what they say in the classic look, card for card and state for state (the golden
  extractor, monitoring/tests/golden.py: the state word, the reasons, every labelled figure and every link the same;
  every text and title of the classic card still there), on the Small, Simple, Detailed, Operator view and Big cards
  and in the pane;
- every card links its tank's water history (Tank › Water) in both looks, and the link resolves (the classic look's to
  the unit's history on Water chemistry); the cards that flow (Simple, Detailed, Operator view) are the design's card
  in the new look (monitoring/_card_next.html), the fitted ones the same markup in both looks (but an empty unit's Big
  card, which says the unit in the new look, as the design's), and a screen's change token is its look's own;
- the classic page loads none of the new look's sheets, the new one both;
- the pages are kept for the browser test (frontend/test/monitoring.pages.ts, `npm run test:pages`) under
  .build/monitor-pages/ (never committed: the repository is public, and nothing here comes from a real database):
  the shell of each screen as the server prints it, the fragments its polls are answered with, the pane, the strip, and
  the cards again after a unit got worse (for the announcer), in English, Norwegian and Turkish."""
import json
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from config import test_shards
from core import ui
from core.language import save_account_language
from core.test_world import (MIXED_BIG, MIXED_FLOW, MIXED_OWN, MOMENT, MONITORING_UNITS, TEST_MIXED_BOARD, TEST_OPERATOR_BOARD,
                              TEST_WALL, monitoring_world, world)
from core.testing import FrozenClock
from farm.models import Tank
from farm.tests.helpers import point_of
from farm.water import services as water

from .golden import Normaliser, Tree, cards_say, multiset_missing

OUT = Path(settings.BASE_DIR) / '.build' / 'monitor-pages'
PAGE, CARDS, PANE = reverse('monitoring:monitor'), reverse('monitoring:cards'), reverse('monitoring:pane')
# The screens the browser test lays out: {name: the page's query}
# The statements of Production units with a unit's drawer open (REVIEW-FINAL-5 F5-3), measured in the test world: a
# stocked unit with several points (TW-16) and an empty one (TW-07), the classic look.
# REVIEW-06-08 M2 (core-fixes-5): the list's density and capacity read the estimate, so the page walks the feeding with
# today's ration of every unit even when the drawer's unit is empty: the policy's reads (assignments, tables, species,
# temperatures, fasts) once for the page, 96 statements for TW-07 at 35078958, where 76 was a plain walk. REVIEW-1 of
# core-fixes-5 (H1, M1): the estimate is its own walk, computed as the system for everyone who may see the stock and read
# from the fish's measured points, so the list's feeding is the plain walk again: 209 for TW-16 at e05e5f12, the same
# whatever the units and the history (farm/tests/test_estimate_walk.py pins that and prints the seconds).
# 217 and 103 since the days gone by are read from the system a unit was in then (FAC-1, 28.12.2026), +5 and +3: each reader of
# them (the estimate, the feeding, the withdrawals; for a stocked unit its own two again) asks whether a unit moved since
# (farm.loops.changed_since, which says why the answer is not kept for the page).
# 211 and 104 since the feeding is read back from the days it is asked for (28.12.2026): what fish are there now is asked
# before their lines are read, and what a page has read of the stock is kept for the page (farm.stock.read.read_once).
# 219 and 106 since the medicine withdrawal is read back from the fish asked (farm.stock.read.Spans): a few small reads where one
# read summed every line of the farm.
# 226 and 109 since the species a sample's limits are judged by are read of its own days (monitoring/tests/test_budget.py
# NARROW_READS): two small reads a water asked about, where one read brought every line the water's units ever had.
BUDGET_DRAWER_STOCKED, BUDGET_DRAWER_EMPTY = 226, 109     # (measured 186 and 76 at cdda8fb1; TW-07 96 at 35078958)
SCREENS = {'small': {'mode': 'small', 'occupancy': 'all'}, 'simple': {'occupancy': 'all'},
           'detailed': {'mode': 'detailed', 'occupancy': 'all'}, 'big': {'mode': 'big', 'occupancy': 'all'},
           'wall': {'mode': 'small', 'occupancy': 'all', 'wall': '1'},
           'wall-big': {'mode': 'big', 'occupancy': 'all', 'wall': '1'}}
STATES = {'Critical', 'Warning', 'No recent data', 'Not all judged', 'Note', 'OK', 'Empty'}
def NB(words):
    """`words` as a card that keeps them whole draws them: their spaces no-break spaces (cards atom)."""
    return words.replace(' ', chr(0xA0))


# The word of each state a sampling point's head says on the design's Detailed card (in English).
POINT_WORDS = {'critical': 'Critical', 'warning': 'Warning', 'blind': 'No recent data', 'unjudged': 'Not all judged',
               'ok': 'OK'}
# A water whose NH₃-N the chemistry core refuses to work out (the ionic strength its conductivity gives is past the
# Davies equation's range: alarms/tests/test_refused_water.py), inside the salmon's NH₃-N limits on the limits' basis:
# "cannot be evaluated", a warning, never OK. Its oxygen with it, fresh.
REFUSED = {'temperature_c': '13', 'oxygen_mg_l': '9', 'ph': '7.2', 'alkalinity_mg_l': '85', 'salinity_ppt': '0.0',
           'tan_mg_l': '0.5', 'conductivity_25_us_cm': '40000'}
# The screens whose cards flow (their templates have no measure): the design's card in the new look.
FLOWING = ('simple', 'detailed', 'operator')
# The screens of Big cards: an empty unit's Big card says more in the new look (the design's), every other card is the
# same markup in both looks.
BIG_SCREENS = ('big', 'wall-big')
# The units whose Big card the browser test opens in the pane too (beside TW-02): an old critical, many values, an
# old sample in the CO2 region of its chart, many criticals, more of them than a card holds, and five of two lines.
PANES = ('TW-08', 'TW-09', 'TW-12', 'TW-10', 'TW-11', 'TW-01', 'TW-14', 'TW-15', 'TW-16')
# What the design's Big card of an empty unit says that the classic one does not: the unit, the chart's place and why it
# is empty, the other points, the stock (in English).
EMPTY_BIG = ('Status', 'Volume', 'Max density', 'Max biomass', 'No chart: there is no fish in this unit.',
             'Other sampling points', 'Stock', 'No fish')


def _runs(node, norm):
    """The runs of text of a node, in order, normalised, outside a screen reader's own words and pictures."""
    for child in node.children:
        if isinstance(child, str):
            if norm(child):
                yield norm(child)
        elif 'sr-only' not in child.classes and child.tag not in ('svg', 'script', 'style'):
            yield from _runs(child, norm)


def _pairs_unsaid(was, now, article, norm):
    """(the pairs of a classic card that the new look's does not say, the runs of text that said them). `was` and `now`
    are golden.cards_say's, `article` the new card's tree. A classic pair is said as a pair of its own, or as a line of
    the same words: in one line (a <p>) its term's run IMMEDIATELY followed by its figure's, in that order (the design's
    "Ration 0.6 kg · Fed today 0 kg"). Each pair and each run says one classic pair once, and the runs that said one are
    the new card's texts no more (the texts' check reads what is left): a figure swapped between two terms, or a term
    left without its figure, is unsaid (REVIEW-1 M3)."""
    from collections import Counter
    pairs, unsaid, spent = Counter(tuple(pair) for pair in now['pairs']), [], []
    lines = [list(_runs(node, norm)) for node in article.walk() if node.tag == 'p']
    used = [set() for _line in lines]
    for pair in map(tuple, was['pairs']):
        if pairs[pair] > 0:
            pairs[pair] -= 1
            continue
        term, figure = pair
        found = next(((index, at) for index, runs in enumerate(lines) for at in range(len(runs) - 1)
                      if runs[at] == term and runs[at + 1] == figure and not {at, at + 1} & used[index]), None)
        if found is None:
            unsaid.append(list(pair))
            continue
        index, at = found
        used[index] |= {at, at + 1}
        spent += [term, figure]
    return unsaid, spent


def _articles(html):
    """{the card's key (data-key): its markup} of the cards of a fragment, in its order."""
    return {re.search(r'data-key="([^"]+)"', article).group(1): article
            for article in re.findall(r'<article .*?</article>', html, re.S)}


def _visible(node):
    """The texts a node shows (not its screen reader's own words, .sr-only)."""
    for child in node.children:
        if isinstance(child, str):
            yield child
        elif 'sr-only' not in child.classes:
            yield from _visible(child)


def _stocked(html):
    """The markup without the cards of the units with no fish (each article whose state is empty)."""
    return re.sub(r'<article [^>]*data-state="empty".*?</article>\n?', '', html, flags=re.S)


# A card that flows in the new look (monitoring/_card_next.html): the design's, on a built-in in the design's order
NEXT_CARD = re.compile(r'<article class="monitor-card [^"]* is-next[^"]*"')
# What the new look adds to a Big card's chart: its frame is a stop of the keyboard with an id of its own (on a phone the
# picture scrolls sideways in it: templates/monitoring/widgets/_chart.html); the classic card's never scrolls.
CHART_STOP = re.compile(r'(<figure class="monitor-chart [^"]*") id="[^"]*chart-[^"]*" tabindex="0"')
# ... and to its other points (each point's age beside its name, a point with no value said once:
# templates/monitoring/widgets/_points.html), and to its reasons where it is drawn at the size of its place (the first
# FIT_REASONS in sight, "+N" for the rest: _card_fit.html).
POINTS_BOX = re.compile(r'<section class="tw:grid tw:grid-cols-\[minmax\(0,1fr\)_auto_auto_auto\].*?</section>', re.S)
REASONS_MORE = re.compile(r'<p class="monitor-reasons-more .*?</p>', re.S)
# ... and what only a card that folds its reasons says: the words that count the folded ones and the line that says the
# card is too full to show them (the fitted Big card's; the design's Big card on the desk shows every reason)
UNFOLDED = re.compile(r'<p class="monitor-(?:reasons-more |overfull")[^>]*>.*?</p>', re.S)
# ... and a full-height card's region of reasons, its lines (rl-N), and the chart's least height (cm-N): the new look's
# sheet draws them (static/css/monitor-next.css).
REGION = re.compile(r' (?:rl|cm)-\d+(?=[" ])')


def _fitted(html):
    """The markup of fitted cards without what each look says its own way: CHART_STOP, the other points' box,
    REASONS_MORE and the reasons a Big card folds, REGION, and the screen's mode on the new look's band (the grid of
    cards that flow takes its columns from it) (the classic markup passes through unchanged but for the points' box)."""
    html = REASONS_MORE.sub('', REGION.sub('', CHART_STOP.sub(r'\1', html))).replace(' data-more>', '>')
    html = re.sub(r'( data-key="band") data-mode="[a-z]*"', r'\1', html)
    return POINTS_BOX.sub('<section points>', html)


def _more_alerts(count, language):
    """What a card says of the `count` alerts it folds, in `language` ("7 more alerts", on a Small card and a Big one:
    a link to the unit's page, where every one is said with its value and its limit)."""
    from django.utils import translation
    with translation.override(language):
        return translation.ngettext('%(count)s more alert', '%(count)s more alerts', count) % {'count': count}


# The link of a card's folded alerts: the unit's page (Production units with its drawer open), whatever the look.
# (its words are its accessible name too, "9 more alerts": REVIEW-FINAL-2 N7)
MORE = re.compile(r'<a class="monitor-reasons-link[^"]*" href="([^"]*)"[^>]*><span class="monitor-more-words">([^<]*)</span>')


def _worst(value, source, language):
    """What a value says of the other fresh value that decided its status ("worst 5.00 · sample": the owner's decision of
    2026-11-29), in `language`."""
    from django.utils import translation
    with translation.override(language):
        return translation.gettext('worst %(value)s · %(source)s') % {'value': value, 'source': translation.gettext(source)}


def _brief_parts(figure):
    """(name, place, value) of a Big card's reason figure: 'Temp. (°C) (TW-16 › Test outlet …) 20.0'."""
    found = re.match(r'^(.*) \(([^()]*)\) (\S+)$', figure)
    return found.groups() if found else (figure.rsplit(' ', 1)[0], '', figure.rsplit(' ', 1)[-1])




class NextPagesTests(FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        made = world(cls.admin, Client())
        # (what was posted answers with its status, 302 when saved; the people's parts say what they made)
        refused = [each for each in made if each.rpartition(': ')[2].isdigit() and not each.endswith(': 302')]
        if refused:
            raise AssertionError(f'the test world was not built: {refused}')
        monitoring_world(cls.admin)
        cls.units = {unit.code: unit for unit in Tank.objects.all()}
        # (and the board of Operator view cards: its address names the board's id)
        from monitoring.models import MonitorBoard
        operator = MonitorBoard.objects.get(name=TEST_OPERATOR_BOARD)
        mixed = MonitorBoard.objects.get(name=TEST_MIXED_BOARD)
        cls.screens = {**SCREENS, 'operator': {'board': str(operator.pk), 'occupancy': 'all'},
                       'mixed': {'board': str(mixed.pk), 'occupancy': 'all'}}

    def setUp(self):
        self.client.force_login(self.admin)
        self.norm = Normaliser(self.units.values(), [], MOMENT.date())

    def ask(self, url, query=None, look=ui.NEXT, language='en'):
        """The answer of `url` in a look and a language (the account's language wins over the cookie: both are set)."""
        save_account_language(self.admin, language)
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        if look == ui.NEXT:
            self.client.cookies[ui.COOKIE] = ui.NEXT
        elif ui.COOKIE in self.client.cookies:
            del self.client.cookies[ui.COOKIE]
        response = self.client.get(url, query or {})
        self.assertIn(response.status_code, (200, 204), f'{url} {query} {look} {language}')
        return response

    def fragment(self, query, look=ui.NEXT, language='en'):
        return self.ask(CARDS, query, look, language).content.decode()

    def lines(self, code):
        """The batch lines of `code`'s card as Simple reads them (read.cards: each line's share, batch and why)."""
        from monitoring import read
        from monitoring.cards import builtin
        return read.cards([self.units[code]], self.admin, read.resolve.Choice(view=builtin.SIMPLE), read.ALL)[0].lines

    def sample(self, code, **values):
        """A sample of `values` at `code`'s middle point half an hour before MOMENT, through the service."""
        return water.record(self.admin, point=point_of(self.units[code]), measured_at=MOMENT - timedelta(minutes=30),
                            source='manual', values={key: Decimal(value) for key, value in values.items()})

    def test_the_world_has_a_card_in_every_state(self):
        said = cards_say(self.fragment(SCREENS['small']), self.norm)
        self.assertEqual({card['state'] for card in said.values()}, STATES)
        expected = {'TW-01': 'OK', 'TW-02': 'Critical', 'TW-03': 'Warning', 'TW-04': 'No recent data',
                    'TW-05': 'Not all judged', 'TW-06': 'Note', 'TW-07': 'Empty', 'TW-08': 'Critical',
                    'TW-09': 'Not all judged', 'TW-10': 'Not all judged', 'TW-11': 'Not all judged', 'TW-12': 'Critical',
                    'TW-13': 'Critical', 'TW-14': 'Critical', 'TW-15': 'Critical', 'TW-16': 'Critical',
                    'TW-17': 'No recent data'}
        self.assertEqual({code: said[code]['state'] for code in expected}, expected)
        self.assertEqual(len(MONITORING_UNITS), len(expected))

    def test_a_card_with_a_stand_in_ration_warns_in_both_looks(self):
        # REVIEW-5 P5-5: TW-17 has fish and a protocol and no temperature measured: its ration reads the salmon's optimum
        # (13 °C), and every card that shows the ration says so as a warning, in the classic and the new look; a Small
        # card shows no ration, and so no warning
        note = 'no temperature measured: ration at 13.0 °C, the species optimum — record a temperature'
        for look in ('', ui.NEXT):
            for mode in ('simple', 'detailed'):
                said = cards_say(self.fragment({'mode': mode}, look=look), self.norm)['TW-17']
                self.assertIn(note, ' '.join(said['texts']), f'{mode} {look}')

    def test_every_card_says_in_the_new_look_what_it_says_in_the_classic_one(self):
        """Every card of every screen says in the new look what it says in the classic one: its state, its reasons, its
        pairs and its links the same, no text and no title gone. On the desk the new look's Big card is the design's
        (monitoring/_card_big.html, the owner's decision of 2026-12-04): it shows every reason where the card flows,
        so it has no need of the words that count the reasons the fitted card folds ("3 more alerts") nor of the line
        that says the card is too full to show them (UNFOLDED: they are left out of the classic card's words). A pair of
        the classic card (a term and its figure) is said as a pair, or as a line of the same words, in one line the
        term's words straight followed by its own figure's, each said once (_pairs_unsaid: the coordinator's decision of
        2026-12-06 on the design's cards that flow, "a pair can become a sub-line with the same words", the design's
        "Next meal" line and its "Losses 212 dead · 4 culled"); the new look may say more pairs."""
        for name, query in self.screens.items():
            for language in ('en', 'nb', 'tr'):
                classic = self.fragment(query, look='', language=language)
                classic = cards_say(UNFOLDED.sub('', classic) if name in ('big', 'mixed') else classic, self.norm)
                html = self.fragment(query, language=language)
                new, trees = cards_say(html, self.norm), self.trees(html)
                self.assertEqual(list(new), list(classic), f'{name} {language}: the cards and their order')
                for code, was in classic.items():
                    with self.subTest(screen=name, language=language, card=code):
                        self.assertSaysTheClassics(was, new[code], trees[code], f'{name} {language} {code}')

    def trees(self, html):
        """{unit code: its card's tree} of a fragment."""
        return {self.norm(node.attrs['data-key'][len('card:'):]): node for node in Tree(html).root.walk()
                if node.tag == 'article' and node.attrs.get('data-key', '').startswith('card:')}

    def assertSaysTheClassics(self, was, now, tree, where):
        """A new look's card says what its classic card says: its state, reasons and links the same, no text and no title
        gone, and its pairs the same, but on a card that flows, the design's (is-next), where a pair may be a line of the
        same words (_pairs_unsaid) and a reason says the classic one's sentence beside its figure and bound."""
        for part in ('state', 'links'):
            self.assertEqual(now[part], was[part], f'{where}: {part}')
        if 'is-next' in tree.classes:
            # (a reason of the design's card says its figure and its bound, the classic card's sentence kept whole
            # for a screen reader: REVIEW-3 R3-M1)
            self.assertEqual(len(now['reasons']), len(was['reasons']), f'{where}: reasons')
            for said, saying in zip(was['reasons'], now['reasons']):
                self.assertIn(said, saying, f'{where}: reasons')
        else:
            self.assertEqual(now['reasons'], was['reasons'], f'{where}: reasons')
        if 'is-next' not in tree.classes:
            self.assertEqual(now['pairs'], was['pairs'], f'{where}: pairs')
        unsaid, spent = _pairs_unsaid(was, now, tree, self.norm)
        self.assertEqual(unsaid, [], f'{where}: pairs that are gone')
        texts = list(now['texts'])
        for run in spent:
            texts.remove(run)
        self.assertEqual(multiset_missing(was['texts'], texts), [], f'{where}: texts that are gone')
        self.assertEqual(multiset_missing(was['titles'], now['titles']), [], f'{where}: titles that are gone')

    def test_the_pane_says_in_the_new_look_what_it_says_in_the_classic_one(self):
        for code in ('TW-02', 'TW-04', 'TW-07'):
            query = {**SCREENS['small'], 'focus': str(self.units[code].pk)}
            classic = cards_say(self.ask(PANE, query, look='').content.decode(), self.norm)
            new = cards_say(self.ask(PANE, query).content.decode(), self.norm)
            self.assertEqual(list(new), [code])
            for part in ('state', 'reasons', 'pairs', 'links'):
                self.assertEqual(new[code][part], classic[code][part], f'{code}: {part}')
            self.assertEqual(multiset_missing(classic[code]['texts'], new[code]['texts']), [])

    def links_of(self, html):
        """{unit code: the hrefs of its card's links to Tank › Water}."""
        found = {}
        for node in Tree(html).root.walk():
            if node.tag == 'article' and node.attrs.get('data-key', '').startswith('card:'):
                code = self.norm(node.attrs['data-key'][len('card:'):])
                found[code] = [each.attrs['href'] for each in node.walk()
                               if each.tag == 'a' and '/water/' in each.attrs.get('href', '')]
        return found

    def test_every_card_links_its_tanks_water_in_both_looks_and_the_link_resolves(self):
        for name, query in SCREENS.items():
            for look in ('', ui.NEXT):
                found = self.links_of(self.fragment(query, look=look))
                self.assertTrue(found, name)
                for code, hrefs in found.items():
                    self.assertEqual(hrefs, [reverse('farm:tank_water', args=[self.units[code].pk])],
                                     f'{name} {look or "classic"} {code}')
        pane = self.ask(PANE, {**SCREENS['small'], 'focus': str(self.units['TW-02'].pk)}).content.decode()
        self.assertIn(f'href="{reverse("farm:tank_water", args=[self.units["TW-02"].pk])}"', pane)
        self.assertIn('id="pane-water-', pane)                  # a second card of its unit on the page: its own id
        # where it leads: Tank › Water in the new look; in the classic look the unit's history on Water chemistry
        from farm.water.views import history_url
        for code in ('TW-01', 'TW-04', 'TW-07'):
            unit = self.units[code]
            address = reverse('farm:tank_water', args=[unit.pk])
            self.assertEqual(self.ask(address).status_code, 200, code)
            self.client.cookies.pop(ui.COOKIE, None)
            response = self.client.get(address)
            self.assertRedirects(response, history_url(unit), fetch_redirect_response=False)
            self.assertEqual(self.client.get(response['Location']).status_code, 200, code)

    def test_the_water_link_is_only_for_a_person_who_may_read_the_water(self):
        """Tank › Water needs the right to read water samples, which the cards do not: a person who may see the cards but
        not the water has no link to it (a link that would answer 403), in both looks; with the right, every card has one."""
        from django.contrib.auth.models import Group, Permission
        address = reverse('farm:tank_water', args=[self.units['TW-02'].pk])
        for codenames, shown in ((('view_stockoperation',), False), (('view_stockoperation', 'view_watermeasurement'), True)):
            person = get_user_model().objects.create_user(f'test.cards{len(codenames)}', f'test.cards{len(codenames)}@example.com')
            group = Group.objects.create(name=f'Test cards {len(codenames)}')
            group.permissions.set(Permission.objects.filter(codename__in=codenames))
            person.groups.add(group)
            self.client.force_login(person)
            for look in ('', ui.NEXT):
                for name in ('small', 'simple', 'big'):
                    with self.subTest(rights=codenames, look=look, screen=name):
                        self.assertEqual(address in self.fragment(SCREENS[name], look=look), shown)
            focus = {**SCREENS['small'], 'focus': str(self.units['TW-02'].pk)}
            self.assertEqual(address in self.ask(PANE, focus).content.decode(), shown)
            self.assertEqual(self.client.get(address).status_code in (200, 302), shown)

    def test_the_flowing_cards_are_the_designs_in_the_new_look_and_the_fitted_ones_the_same_markup(self):
        """A card that flows (Simple, Detailed, Operator view) is the design's card in the new look, every card of the
        screen, and never in the classic look (monitoring/_card_next.html: what it says is the classic card's, the test
        above; the classic card is the golden one, test_golden); a fitted card (Small, Big, the pane's, a wall's) is the
        same markup in both looks, byte for byte, the new look's sheet drawing it as the design does
        (static/css/monitor-next.css), but for what the design's Big card of an empty unit says that the classic one
        does not (the test below) and the chart's frame, a stop of the keyboard in the new look (CHART_STOP).
        On the desk the new look's Big card is the design's (monitoring/_card_big.html, `is-big`), every one of the Big
        screen and of a board's Big cards, and never in the classic look: the owner's decision of 2026-12-04 ("the
        monitoring cards follow the design console's design, Big included"), which RETIRES the assertion that the desk's Big
        card is the classic card's markup (it held for the Big screen and the mixed board's Big cards until then); a
        wall of Big cards and the pane keep the fitted card, the same markup in both looks."""
        for name, query in self.screens.items():
            new, classic = self.fragment(query), self.fragment(query, look='')
            cards = classic.count('<article class="monitor-card ')
            self.assertTrue(cards, name)
            self.assertNotIn(' is-next', classic, name)
            self.assertNotIn(' is-big"', classic, name)
            if name in FLOWING:
                self.assertEqual(len(NEXT_CARD.findall(new)), cards, name)
            elif name == 'mixed':
                fitted = {key: article for key, article in _articles(classic).items()
                          if ' is-fit ' in article and ' data-fill' not in article}
                self.assertTrue(fitted, name)
                self.assertEqual({key: _fitted(article) for key, article in _articles(new).items() if key in fitted},
                                 {key: _fitted(article) for key, article in fitted.items()})
                self.assertEqual(new.count(' is-big"'), classic.count(' data-fill'), name)
                self.assertNotIn(' data-fill', new, name)
            elif name == 'big':
                self.assertEqual(new.count(' is-big"'), cards, name)
                self.assertNotIn(' is-fit ', new, name)
                self.assertEqual(classic.count(' data-fill'), cards, name)
            elif name in BIG_SCREENS:
                self.assertNotIn(' is-big"', new, name)
                self.assertEqual(_fitted(_stocked(new)), _fitted(_stocked(classic)), name)
                self.assertEqual(len(CHART_STOP.findall(new)), len(re.findall(r'<svg class="monitor-chart-svg', new)), name)
                self.assertGreaterEqual(cards - _stocked(classic).count('<article class="monitor-card '), 2, name)
            else:
                self.assertEqual(_fitted(new), _fitted(classic), name)
        focus = {**SCREENS['small'], 'focus': str(self.units['TW-02'].pk)}
        self.assertEqual(_fitted(self.ask(PANE, focus).content.decode()), _fitted(self.ask(PANE, focus, look='').content.decode()))

    def test_an_empty_units_big_card_says_the_unit_in_the_new_look(self):
        """The design's Big card of a unit with no fish says the unit itself, as the overview's Small card of an empty
        unit does (monitoring/_empty_cells.html: its status, volume, maximum density and maximum biomass), then the
        boxes the design draws on it with the template's own widgets (monitoring/cards/render.py shown): the chart's
        place saying there is no fish (no chart is drawn), what to dose, the other sampling points (their water as
        read) and the stock (no fish); on the Big screen, its wall and in the pane, in the three languages. The classic
        Big card is as it was (none of it), and a stocked unit's Big card has no cells in either look."""
        for name in BIG_SCREENS:
            for language in ('en', 'nb', 'tr'):
                for look in (ui.NEXT, ''):
                    articles = _articles(self.fragment(SCREENS[name], look=look, language=language))
                    empty = [key for key, article in articles.items() if 'data-state="empty"' in article]
                    self.assertGreaterEqual(len(empty), 2, f'{name} {language} {look}')
                    for key, article in articles.items():
                        with self.subTest(screen=name, language=language, look=look or 'classic', card=key):
                            self.assertEqual('class="monitor-cells' in article, look == ui.NEXT and key in empty)
                            for box in ('chart', 'points', 'stock'):
                                self.assertEqual(f'class="w w-{box} ' in article, key not in empty or look == ui.NEXT,
                                                 box)
        for look, says in ((ui.NEXT, True), ('', False)):
            said = cards_say(self.fragment(SCREENS['big'], look=look), self.norm)
            for code in ('TW-07', 'TX-01'):
                found = ' '.join([*said[code]['texts'], *(' '.join(pair) for pair in said[code]['pairs'])])
                for words in EMPTY_BIG:
                    self.assertEqual(words in found, says, f'{look or "classic"} {code}: {words}')
        focus = {**SCREENS['small'], 'focus': str(self.units['TW-07'].pk)}
        pane = self.ask(PANE, focus).content.decode()
        self.assertNotIn('class="monitor-cells', self.ask(PANE, focus, look='').content.decode())
        said = cards_say(pane, self.norm)['TW-07']
        self.assertEqual(said['state'], 'Empty')
        for words in EMPTY_BIG:
            self.assertIn(words, ' '.join(said['texts']))
        # (review 2, N6) nothing about fish it has not, and the chart's place says why once
        self.assertNotIn('for these fish', ' '.join(said['texts']))
        self.assertEqual(said['texts'].count('No chart: there is no fish in this unit.'), 1, said['texts'])

    def test_the_big_cards_water_says_whether_its_tiles_hold_it(self):
        """Whether a Big card's water is drawn as the design's tiles is the server's one answer (monitoring/cards/render.py
        tiled: one column of at most eight values, in a place of the template that holds two lines of four tiles), said
        on the rows' frame as `data-tiles="4"` (the tiles to a line) in both looks, which the new look's sheet draws
        from (never a count of a table's children). Five and eight values on the built-in Big card: tiles; ten (TW-09),
        fifteen and seventeen (TW-10, TW-11): none, ONE column of rows (two columns of rows do not fit side by side in
        the Big card's water place: render.water_rows; review 2, N1, they lay over each other); five values on a farm's
        full-height template whose water's place is low (the mixed board's TW-06): none. On the Big screen, its wall,
        the mixed board and in the pane."""
        from monitoring.cards import catalogue
        from monitoring.cards.render import WATER_TILES
        self.assertEqual(WATER_TILES, catalogue.WIDGETS['water_table'].tiles[0] * catalogue.WIDGETS['water_table'].tiles[1])
        built_in = {'TT-01': True, 'TW-01': True, 'TW-04': True, 'TW-09': False, 'TW-10': False, 'TW-11': False}
        for name, expected in (('big', built_in), ('wall-big', built_in),
                               ('mixed', {**{code: True for code in MIXED_BIG}, MIXED_OWN: False})):
            for look in (ui.NEXT, ''):
                articles = {self.norm(key[len('card:'):]): article
                            for key, article in _articles(self.fragment(self.screens[name], look=look)).items()}
                for code, tiles in expected.items():
                    frames = re.findall(r'<div class="monitor-rows[^"]*"([^>]*)>', articles[code])
                    with self.subTest(screen=name, look=look or 'classic', card=code):
                        self.assertTrue(frames)
                        self.assertEqual([' data-tiles="4"' in frame for frame in frames], [tiles] * len(frames))
                        values = len(re.findall(r'role="rowheader"', articles[code]))
                        if code in ('TW-10', 'TW-11'):
                            self.assertEqual((values, articles[code].count('role="table"')),
                                             (15 if code == 'TW-10' else 17, 1))
        for code, tiles in (('TW-02', True), ('TW-09', False)):
            pane = self.ask(PANE, {**SCREENS['small'], 'focus': str(self.units[code].pk)}).content.decode()
            self.assertEqual(' data-tiles="4"' in pane, tiles, code)

    def test_a_fitted_cards_markup_is_the_same_on_a_board_that_mixes_them(self):
        """The mixed board (core/test_world.py mixed_board): Small cards, two Big ones, one drawn with a farm's own
        full-height template and Simple cards that flow, in the farm's one order; every fitted card the same markup in
        both looks (none of them empty), but the Big cards' chart frames, a stop of the keyboard in the new look
        (CHART_STOP); the cards that flow are the design's card in the new look. The Big ones, the built-in's and the
        farm's own full-height one, are the design's Big card on the desk in the new look (monitoring/_card_big.html: the
        owner's decision of 2026-12-04), the fitted card in the classic one."""
        new, classic = self.fragment(self.screens['mixed']), self.fragment(self.screens['mixed'], look='')
        articles = {self.norm(key[len('card:'):]): article for key, article in _articles(new).items()}
        before = {self.norm(key[len('card:'):]): article for key, article in _articles(classic).items()}
        self.assertEqual(list(articles), list(before))
        for code, article in articles.items():
            with self.subTest(card=code):
                big = code in (*MIXED_BIG, MIXED_OWN)
                self.assertEqual(' data-fill' in before[code], big)
                self.assertEqual(' is-big"' in article, big)
                self.assertEqual(' is-fit ' in article, code not in MIXED_FLOW and not big)
                self.assertEqual(bool(NEXT_CARD.search(article)), code in MIXED_FLOW)
                if code not in MIXED_FLOW and not big:
                    self.assertEqual(_fitted(article), _fitted(before[code]))

    def flowing(self, screen, code, look=ui.NEXT, query=None):
        """The markup of `code`'s card on a screen of cards that flow."""
        articles = _articles(self.fragment(query or SCREENS[screen], look=look))
        return next(article for key, article in articles.items() if self.norm(key[len('card:'):]) == code)

    def point_head(self, card, name):
        """(state, its word) the head of the point `name` says on a card that flows, with the state's glyph beside the
        word (one state, never two); None where the head says no state."""
        points = [node for node in Tree(card).root.walk() if 'monitor-point' in node.classes]
        heads = [next(child for child in point.children if not isinstance(child, str)) for point in points]
        head = next(head for head in heads if head.text().strip().startswith(name))
        said = [node for node in head.walk() if 'monitor-point-state' in node.classes]
        if not said:
            return None
        self.assertEqual(len(said), 1, name)
        (state,) = [each[len('is-'):] for each in said[0].classes if each.startswith('is-')]
        self.assertTrue([node for node in said[0].walk() if f'monitor-shape-{state}' in node.classes], name)
        return state, ' '.join(said[0].text().split())

    @staticmethod
    def card_state(card):
        """The state a card is drawn in (its article's class)."""
        return re.search(r'<article class="monitor-card monitor-(\w+)', card).group(1)

    def test_the_cards_that_flow_say_it_as_the_design_draws_it(self):
        """The owner's decision of 2026-12-04 (the monitoring cards follow the design), the design's Simple and Detailed
        cards ("Suderra Console", Monitoring, the flowing cards), in the new look only:
        - an empty unit's card says the unit in four cells;
        - the "Next meal" box: "No ration" beside the dash where there is none, why a batch has none, the day's line,
          and where one batch plans the day's meals and has a ration, the meal board's pips of them with its words ("N
          meals done, M planned", each clause kept whole), none where the line says why there is no ration (REVIEW-1
          M2), and the feed of the next meal as the meal board names it, before the day's line (REVIEW-3);
        - the fish's further figures under the box, the treatments after the tasks (render.flow_moves);
        - the Detailed card's week of feeding under "Feeding", its water under "Water by sampling point", each point's
          head saying its state in a glyph and a word, the water's own judgement of the point (TT-01's oxygen, decided
          critical by a sample, makes its point critical: REVIEW-1 H1; TW-12's oxygen a day old, critical as its card),
          never OK for a value with no limit or an old one (M1), a point with no value saying "no data" (the cases of
          REVIEW-2 R2-H1 below);
        - the screen's mode on its band, from which the grid takes the design's columns (M5): the mode the switch says
          the screen is in, so a board's address asking for Detailed is the board's own, Simple's (REVIEW-2 R2-L4).
        The classic cards say none of it; every card says what the classic one says (the parity test above)."""
        for screen in ('simple', 'detailed'):
            with self.subTest(screen=screen, part='empty'):
                empty = self.flowing(screen, 'TW-07')
                self.assertIn('class="monitor-cells', empty)
                for word in ('Status', 'Volume', 'Max density', 'Max biomass'):
                    self.assertIn(f'>{word}</span>', empty)
            with self.subTest(screen=screen, part='no ration'):
                for code in ('TT-01', 'TW-14'):
                    card = self.flowing(screen, code)
                    box = next(node for node in Tree(card).root.walk() if 'monitor-meal-box' in node.classes)
                    self.assertIn('No ration', box.text(), code)
                    self.assertNotIn('monitor-pip', card, code)
                tt01 = next(node for node in Tree(self.flowing(screen, 'TT-01')).root.walk()
                            if 'monitor-meal-box' in node.classes)
                self.assertIn('No protocol is assigned to these fish.', tt01.text())
            with self.subTest(screen=screen, part='pips'):
                card = self.flowing(screen, 'TW-01')
                pips = re.findall(r'<span class="monitor-pip(?: is-(\w+))?"></span>', card)
                self.assertEqual(pips, ['coming', '', '', ''])
                self.assertIn(f'<span class="monitor-meal-count">{NB("0 meals done")}, {NB("4 planned")}</span>', card)
                line = re.search(r'<p class="monitor-meal-line">(.*?)</p>', card).group(1)
                self.assertTrue(line.startswith('<span class="monitor-meal-feed">TF-3, 3 mm</span> · '), line)
            with self.subTest(screen=screen, part='order'):
                card = self.flowing(screen, 'TW-01')
                order = [card.find(part) for part in ('class="metrics monitor-figures"', 'class="monitor-meal-box"',
                                                      'class="monitor-meal-line"', 'class="monitor-fish-more"')]
                self.assertNotIn(-1, order)
                self.assertEqual(order, sorted(order))
                self.assertIn(' in-design-order"', card)
            with self.subTest(screen=screen, part='classic'):
                for code in ('TT-01', 'TW-01', 'TW-07'):
                    classic = self.flowing(screen, code, look='')
                    for part in ('monitor-meal-box', 'monitor-pip', 'monitor-cells', 'monitor-part-name', 'in-design-order'):
                        self.assertNotIn(part, classic, code)
        with self.subTest(part='mode'):
            for screen in ('simple', 'detailed'):
                self.assertIn(f'data-key="band" data-mode="{screen}"', self.fragment(SCREENS[screen]))
            flipped = {**SCREENS['simple'], 'flip': str(self.units['TT-01'].pk)}
            self.assertIn('data-key="band" data-mode="simple"', self.fragment(flipped))
            self.assertNotIn('data-mode=', self.fragment(SCREENS['simple'], look=''))
            board = {**self.screens['operator'], 'mode': 'detailed'}
            self.assertIn('data-key="band" data-mode="simple"', self.fragment(board))
        detailed = self.flowing('detailed', 'TW-01')
        with self.subTest(part='detailed'):
            self.assertRegex(detailed, r'<h4 class="monitor-part-name">Feeding</h4>\s*<dl class="monitor-rows">')
            self.assertIn('<h4 class="monitor-part-name">Water by sampling point</h4>', detailed)
            self.assertRegex(detailed, r'<p class="row-sub monitor-fish-line"><span class="monitor-line-name">Losses</span> <span>0</span> · ')
            self.assertLess(detailed.find('class="w w-tasks'), detailed.find('class="w w-health'))
        # each point's head: the water's judgement of the point, its glyph and its word
        expected = {('TT-01', 'Middle'): 'critical', ('TW-01', 'Middle'): 'ok', ('TW-02', 'Middle'): 'critical',
                    ('TW-03', 'Middle'): 'warning', ('TW-04', 'Middle'): 'blind', ('TW-05', 'Middle'): 'unjudged',
                    ('TW-08', 'Middle'): 'critical', ('TW-08', 'Bottom drain'): 'blind',
                    ('TW-12', 'Middle'): 'critical', ('TW-17', 'Middle'): 'blind'}
        for (code, name), state in expected.items():
            with self.subTest(part='point', card=code, point=name):
                self.assertEqual(self.point_head(self.flowing('detailed', code), name), (state, POINT_WORDS[state]))
        with self.subTest(part='no data'):
            points = [node for node in Tree(detailed).root.walk() if 'monitor-point' in node.classes]
            empty = [point for point in points if not [node for node in point.walk() if node.tag == 'dt']]
            self.assertTrue(empty, 'TW-01 has a point with no value')
            for point in empty:
                self.assertIn('no data', point.text())
                self.assertFalse([node for node in point.walk() if node.tag == 'dl'], 'no empty list before "no data"')
                self.assertFalse([node for node in point.walk() if 'monitor-point-state' in node.classes])

    def test_a_fed_meal_is_said_against_its_own_words(self):
        """A day with a meal fed, so the ration, what was fed and what remains differ (REVIEW-1 M3 d): the design's line
        says each figure after its own term, the parity test binds each to it, and the meal board's pips count it."""
        from core.test_world import this_morning
        from decimal import Decimal
        from farm.feeding.services import record_feeding
        from farm.stock.dates import local_today
        from monitoring import read
        from monitoring.cards import builtin
        unit = self.units['TW-01']
        line = read.cards([unit], self.admin, read.resolve.Choice(view=builtin.SIMPLE), read.ALL)[0].lines[0]
        record_feeding(self.admin, unit=unit, day=local_today(unit), feed=line['share'].end.band.feed,
                       amount_kg=Decimal('0.15'), time=this_morning(unit, 7, 30), meals=1)
        for screen in ('simple', 'detailed'):
            with self.subTest(screen=screen):
                classic, html = self.fragment(SCREENS[screen], look=''), self.fragment(SCREENS[screen])
                was, now = cards_say(classic, self.norm)['TW-01'], cards_say(html, self.norm)['TW-01']
                self.assertSaysTheClassics(was, now, self.trees(html)['TW-01'], screen)
                card = self.flowing(screen, 'TW-01')
                # (the ration grows with the fish's estimated weight once fed: each figure after its own term, all three
                # different)
                figures = dict(re.findall(r'<span class="monitor-line-name">([^<]+)</span> <b>([^<]+)</b>', card))
                self.assertEqual(figures['Fed today'], '0.15 kg')
                self.assertEqual(len({figures['Ration'], figures['Fed today'], figures['Remaining']}), 3, figures)
                self.assertEqual(re.findall(r'<span class="monitor-pip(?: is-(\w+))?"></span>', card), ['fed', 'coming', '', ''])
                self.assertIn(f'<span class="monitor-meal-count">{NB("1 meal done")}, {NB("4 planned")}</span>', card)

    def test_the_card_counts_the_days_meals_once(self):
        """REVIEW-2 R2-L2, the coordinator's decision of 2026-12-07: ONE count of the day's meals fed and ONE wording of
        it, the day's (UnitDay.meals_done), never capped at the plan, on the card and on the meal board in both looks
        alike, through the board's own helper (farm.templatetags.feeding day_meals): a fifth meal on a plan of four is
        "5 meals done, 4 planned" (each clause kept whole on the card) beside the line's "5 meals", never "4 of 4
        meals done", and draws the plan's four
        pips, each fed."""
        from core.test_world import this_morning
        from farm.feeding.services import record_feeding
        from farm.stock.dates import local_today
        unit = self.units['TW-01']
        record_feeding(self.admin, unit=unit, day=local_today(unit), feed=self.lines('TW-01')[0]['share'].end.band.feed,
                       amount_kg=Decimal('0.15'), time=this_morning(unit, 7, 30), meals=5)
        for screen in ('simple', 'detailed'):
            with self.subTest(screen=screen):
                card = self.flowing(screen, 'TW-01')
                self.assertIn('<span class="monitor-line-pair">5 meals</span>', card)
                self.assertIn(f'<span class="monitor-meal-count">{NB("5 meals done")}, {NB("4 planned")}</span>', card)
                self.assertEqual(re.findall(r'<span class="monitor-pip(?: is-(\w+))?"></span>', card), ['fed'] * 4)
        with self.subTest(board='classic'):
            board = self.ask(reverse('farm:meal_board'), look='').content.decode()
            said = re.findall(r'aria-label="(\d+ meals? done, \d+ planned)"', board)
            self.assertEqual(said.count('5 meals done, 4 planned'), 1, said)
            self.assertNotIn('of 4 meals done', board)
        with self.subTest(board='next'):
            from core.island_props import props_of
            rows = props_of(self.ask(reverse('farm:meal_board')).content.decode(), 'list-page')['table']['rows']
            today = next(row['cells']['today'] for row in rows if row['cells']['unit']['text'] == 'TW-01')
            self.assertEqual(today['pips'], {'states': ['done'] * 4, 'label': '5 meals done, 4 planned'})

    def test_no_pip_is_drawn_for_a_fast_nor_for_several_batches(self):
        """REVIEW-2 R2-L3: the day's pips are drawn only for ONE production batch that plans the day's meals and has a
        ration (cards meal_line). TW-01 fasting before a transport planned for tomorrow (the handling rules' fast, 24 h:
        its line says why, and it has no ration), TW-03 holding a second batch of salmon (two lines, each with its
        ration): neither card draws a pip or says "N meals done, M planned"; each says its day's line, TW-01 why it
        fasts."""
        from farm.stock.dates import local_today
        from farm.tests.helpers import stock_fish
        tw01, tw03 = self.units['TW-01'], self.units['TW-03']
        tw01.plan_items.create(kind='transport', date=local_today(tw01) + timedelta(days=1),
                               batch=self.lines('TW-01')[0]['batch'])
        stock_fish(self.admin, tw03, 500, '50', 5, species=self.lines('TW-03')[0]['batch'].species)
        self.assertEqual([bool(line['why']) for line in self.lines('TW-01')], [True])     # (the fast: no ration, why)
        self.assertEqual([bool(line['why']) for line in self.lines('TW-03')], [False, False])
        for screen in ('simple', 'detailed'):
            for code in ('TW-01', 'TW-03'):
                with self.subTest(screen=screen, card=code):
                    card = self.flowing(screen, code)
                    self.assertNotIn('monitor-pip', card)
                    self.assertNotIn('monitor-meal-count', card)
                    self.assertIn('class="monitor-meal-line"', card)
            with self.subTest(screen=screen, part='why'):
                box = next(node for node in Tree(self.flowing(screen, 'TW-01')).root.walk()
                           if 'monitor-meal-box' in node.classes)
                self.assertIn('Fasting before the transport', box.text())

    def test_a_template_the_validator_refuses_is_drawn_as_the_built_in_detailed_whole(self):
        """REVIEW-2 N4, the coordinator's decision of 2026-12-07: a template is used whole or not at all, never half. A
        farm's own template whose stored layout the validator refuses is drawn as the built-in Detailed card whole, its
        order too: TW-01's card on a board whose row names a copy of Detailed laid out in the reverse order, with an
        option no widget has, draws the built-in Detailed card's parts in the built-in's order and in the design's
        order (the fish's further figures under the "Next meal" box, the treatments after the tasks), and its flip link
        is the built-in's, never the refused template's own (REVIEW-3 R3-L2: the copy flips to Big)."""
        from monitoring import read
        from monitoring.cards import builtin, validate
        from monitoring.models import MonitorBoard
        from monitoring.services import copy_template
        detailed = read.cards([self.units['TW-01']], self.admin, read.resolve.Choice(view=builtin.DETAILED), read.ALL)
        own = copy_template(self.admin, detailed[0].template.template)
        bottom = max(widget['y'] + widget['h'] for widget in builtin.DETAILED_LAYOUT['widgets'])
        layout = {**builtin.DETAILED_LAYOUT, 'widgets': [
            {**widget, 'y': bottom - widget['y'] - widget['h'],
             **({'opts': {**widget.get('opts', {}), 'nonsense': '1'}} if widget['id'] == 'w1' else {})}
            for widget in builtin.DETAILED_LAYOUT['widgets']]}
        self.assertTrue([problem for problem in validate.validate(layout) if problem.severity == validate.ERROR])
        type(own).objects.filter(pk=own.pk).update(layout=layout, expanded_id=builtin.BIG)   # (as an older version)
        board = MonitorBoard.objects.create(name='Test refused template', default_template_id=builtin.DETAILED)
        board.rows.create(unit=self.units['TW-01'], template=own)
        with self.assertLogs('monitoring.cards.resolve', 'ERROR'):
            card = self.flowing('detailed', 'TW-01', query={'board': str(board.pk), 'occupancy': 'all'})
        self.assertIn(f'data-template="{own.pk}"', card)
        detailed = self.flowing('detailed', 'TW-01')

        def parts(html):
            return re.findall(r'class="w w-([a-z_]+)', html)
        self.assertEqual(parts(card), parts(detailed))

        def flip(html):
            return re.search(r'class="monitor-flip"[^>]*>([^<]*)</a>', html).group(1)
        self.assertEqual(flip(card), flip(detailed))
        self.assertIn(' in-design-order"', card)
        self.assertLess(card.find('class="w w-tasks'), card.find('class="w w-health'))
        box = card.split('class="monitor-meal-box"')[1].split('<div class="w w-')[0]
        self.assertIn('class="monitor-fish-more"', box)

    def test_a_points_head_is_never_better_than_its_waters_own_judgement(self):
        """REVIEW-2 R2-H1 (safety): the head of a stocked unit's middle point on the design's Detailed card says the
        water's own judgement of the point, the one that makes the card's state (read.water_rungs), never a better one
        from the values the card shows, in its word and its glyph, each as its card:
        - TW-12, its oxygen a day old and a fresh pH beside it: critical (a unit with fish whose oxygen has no fresh
          value), never "no recent data" from its old values;
        - TW-06, its only sample voided and a fresh one with no oxygen (none in the window): critical, never a green OK
          from the values it shows;
        - TW-17, no temperature measured: no recent data;
        - TW-01, a fresh sample whose NH₃-N the chemistry core refuses to work out (REFUSED): a warning, never OK."""
        for sample in point_of(self.units['TW-06']).samples.all():
            water.void(self.admin, sample, 'Test sample of another unit')
        self.sample('TW-06', temperature_c='13', ph='7.2', alkalinity_mg_l='85')
        self.sample('TW-12', ph='7.2')
        self.sample('TW-01', **REFUSED)
        for code, state in (('TW-12', 'critical'), ('TW-06', 'critical'), ('TW-17', 'blind'), ('TW-01', 'warning')):
            with self.subTest(card=code):
                card = self.flowing('detailed', code)
                self.assertEqual(self.card_state(card), state)
                self.assertEqual(self.point_head(card, 'Middle'), (state, POINT_WORDS[state]))

    def test_a_missing_temperature_is_never_ok_where_every_value_shown_is(self):
        """REVIEW-2 R2-H1, the rule itself (R2-L1: a direct call, not the markup): TW-17's middle point, its temperature
        never measured, its other values fresh and inside their limits, the O₂ (%) its temperature would give taken
        out of what is shown: its head says no recent data, as its card (read.water_rungs: a missing temperature), never
        OK from the values shown, all of them OK."""
        from types import SimpleNamespace
        from monitoring import read
        from monitoring.cards import builtin
        from monitoring.templatetags.cards import point_state
        card = read.cards([self.units['TW-17']], self.admin, read.resolve.Choice(view=builtin.DETAILED), read.ALL)[0]
        middle = card.middle_water
        del middle.readings['oxygen_saturation_pct']
        self.assertNotIn('temperature_c', middle.readings)
        self.assertEqual(point_state(card, middle, SimpleNamespace(opts={'points': 'all', 'parameters': 'all'})),
                         ('blind', 'No recent data'))

    def test_a_farms_template_of_the_key_values_heads_a_point_by_its_waters_judgement(self):
        """REVIEW-2 R2-H1: a farm's own template whose water shows every point's key values only heads each point by
        the water's own judgement of it, never by the values it shows: TW-01 with a fresh critical CO₂ (not a key
        value) is critical, TW-06 with a fresh NH₃-N the chemistry core refuses to work out (REFUSED: not shown
        either) a warning, each as its card."""
        from monitoring.cards import builtin
        from monitoring.cards.catalogue import KEY_WATER
        layout = {**builtin.DETAILED_LAYOUT, 'widgets': [
            {**widget, 'opts': {**widget['opts'], 'parameters': 'key'}} if widget['type'] == 'water_table' else widget
            for widget in builtin.DETAILED_LAYOUT['widgets']]}
        self.sample('TW-01', co2_mg_l='20')
        self.sample('TW-06', **REFUSED)
        for code, state in (('TW-01', 'critical'), ('TW-06', 'warning')):
            with self.subTest(card=code):
                card = self.preview(layout, code, flowing=True)
                self.assertNotIn('in-design-order', card)                  # (a farm's own: its own layout)
                middle = next(node for node in Tree(card).root.walk()
                              if 'monitor-point' in node.classes and node.text().strip().startswith('Middle'))
                self.assertEqual(len([node for node in middle.walk() if node.tag == 'dt']), len(KEY_WATER))
                self.assertEqual(self.card_state(card), state)
                self.assertEqual(self.point_head(card, 'Middle'), (state, POINT_WORDS[state]))

    def test_a_value_no_limit_is_ever_set_for_never_makes_a_point_no_limit(self):
        """REVIEW-2 R2-M1: a value no limit is ever set for (NH₄-N, worked out from the TAN for reading) never makes a
        point's head "Not all judged"; a value that takes a limit and has none for these fish does (TW-05's nitrite, above).
        TW-01 with its TAN measured beside its water's other values, the salmon given TAN limits here: its NH₄-N
        shown, its point OK as its card."""
        self.lines('TW-01')[0]['batch'].species.water_limits.create(
            parameter='tan_mg_l', water_type='any', warning_high=Decimal('1'), critical_high=Decimal('2'))
        self.sample('TW-01', temperature_c='13', oxygen_mg_l='9', ph='7.4', alkalinity_mg_l='85', tan_mg_l='0.4')
        card = self.flowing('detailed', 'TW-01')
        self.assertIn('NH₄-N (mg/L)', card)
        self.assertEqual(self.card_state(card), 'ok')
        self.assertEqual(self.point_head(card, 'Middle'), ('ok', 'OK'))

    def test_a_reason_says_its_value_and_its_limit(self):
        """REVIEW-3 R3-M1: a reason of the design's card says the value and the bound it is past, as the design's ("…
        6.50 mg/L, warning below 7.00") and the band's chips do (read.Reason.brief), the classic card's sentence kept
        whole for a screen reader: TW-02's oxygen past its critical limit, TW-03's past its warning one, in both
        screens that flow."""
        for screen in ('simple', 'detailed'):
            for code, said, bound, sentence in (
                    ('TW-02', 'O₂ (mg/L) 5.00', '· critical limit 6.00', 'Dissolved oxygen (mg/L O₂): Critical'),
                    ('TW-03', 'O₂ (mg/L) 6.50', '· warning limit 7.00', 'Dissolved oxygen (mg/L O₂): Warning')):
                with self.subTest(screen=screen, card=code):
                    reasons = re.search(r'<ul class="monitor-reasons" role="list">(.*?)</ul>',
                                        self.flowing(screen, code), re.S).group(1)
                    self.assertIn(f'<span class="monitor-reason-figure">{said}</span>', reasons)
                    self.assertIn(f'<span class="monitor-reason-bound">{bound}</span>', reasons)
                    self.assertIn(f'<span class="sr-only"> ({sentence})</span>', reasons)

    def test_the_density_bar_marks_80_percent_and_turns_amber_above_it(self):
        """REVIEW-3, the design's density bar: a tick at 80 % of the capacity, the fill grey, amber above 80 % (the
        new look's card only: the classic card's and the drawer's bar stay as they are). TW-01's maximum density
        lowered so its 50 kg are 83 % of what it may hold."""
        card = self.flowing('simple', 'TW-01')
        self.assertIn('<line class="capacity-tick"', card)
        self.assertNotIn('is-high', re.search(r'<svg class="capacity-bar[^"]*"', card).group(0))
        self.assertNotIn('capacity-tick', self.flowing('simple', 'TW-01', look=''))
        unit = self.units['TW-01']
        type(unit).objects.filter(pk=unit.pk).update(max_density_kg_m3=Decimal('0.6'))       # 60 kg: 50 kg is 83 %
        card = self.flowing('simple', 'TW-01')
        self.assertIn('<svg class="capacity-bar capacity-bar-large is-high"', card)

    def test_where_a_unit_is_nearly_full_is_the_platform_owners(self):
        """FPG-22: the 80 % was written in the template. The tick and the amber follow the setting, 1 to 100."""
        from django.db import IntegrityError, transaction
        from core.models import PlatformSettings
        unit = self.units['TW-01']
        type(unit).objects.filter(pk=unit.pk).update(max_density_kg_m3=Decimal('0.6'))       # 60 kg: 50 kg is 83.3 %
        self.assertIn('x1="80" x2="80"', self.flowing('simple', 'TW-01'))
        for mark, high in ((83, True), (84, False)):
            PlatformSettings.objects.update(capacity_high_percent=mark)
            card = self.flowing('simple', 'TW-01')
            with self.subTest(mark=mark):
                self.assertIn(f'x1="{mark}" x2="{mark}"', card)
                self.assertEqual('is-high' in re.search(r'<svg class="capacity-bar[^"]*"', card).group(0), high)
        for refused in (0, 101):
            with self.subTest(refused=refused), self.assertRaises(IntegrityError), transaction.atomic():
                PlatformSettings.objects.update(capacity_high_percent=refused)

    def test_the_meals_words_in_each_language(self):
        """REVIEW-3 R3-L7: the meal's words in Norwegian and Turkish on TW-01's card, each clause kept whole."""
        for language, done, planned in (('nb', '0 måltider gitt', '4 planlagt'),
                                        ('tr', '0 öğün verildi', '4 planlandı')):
            with self.subTest(language=language):
                articles = _articles(self.fragment(SCREENS['simple'], language=language))
                card = next(article for key, article in articles.items()
                            if self.norm(key[len('card:'):]) == 'TW-01')
                self.assertIn(f'<span class="monitor-meal-count">{NB(done)}, {NB(planned)}</span>', card)

    def test_two_batches_on_the_meal_board_each_say_the_units_meals(self):
        """REVIEW-3 R3-L7: TW-03 holding a second batch of salmon, fed two meals: each batch's line on the meal board,
        in both looks, says the meals ITS fish were fed (every feeding of the unit's production fish is split among its
        batches), "2 meals done, 4 planned"."""
        from core.test_world import this_morning
        from farm.feeding.services import record_feeding
        from farm.stock.dates import local_today
        from farm.tests.helpers import stock_fish
        from core.island_props import props_of
        tw03 = self.units['TW-03']
        first = self.lines('TW-03')[0]
        second = stock_fish(self.admin, tw03, 500, '50', 5, species=first['batch'].species)
        record_feeding(self.admin, unit=tw03, day=local_today(tw03), feed=first['share'].end.band.feed,
                       amount_kg=Decimal('0.3'), time=this_morning(tw03, 7, 30), meals=2)
        codes = {first['batch'].code, second.code}
        classic = self.ask(reverse('farm:meal_board'), look='').content.decode()
        said = {}
        for row in classic.split('<tr')[1:]:
            code = re.search(r'<td class="board-fish"><span class="ui-code">([^<]+)</span>', row)
            words = re.search(r'class="ui-pips" role="img" aria-label="([^"]+)"', row)
            if code and code.group(1) in codes:
                said[code.group(1)] = words.group(1) if words else None
        self.assertEqual(said, {code: '2 meals done, 4 planned' for code in codes})
        rows = props_of(self.ask(reverse('farm:meal_board')).content.decode(), 'list-page')['table']['rows']
        said = {row['cells']['batch']['text']: row['cells']['today']['pips']['label'] for row in rows
                if row['cells']['batch']['text'] in codes}
        self.assertEqual(said, {code: '2 meals done, 4 planned' for code in codes})

    def test_a_fasts_first_day_before_its_start_keeps_the_meals_squares(self):
        """REVIEW-3 R3-L7: on the first day of a fast that starts tonight (a transport tomorrow, the salmon's rule here
        one hour: from 23:00), before it starts, TW-01's card keeps the day's ration and its squares beside it, and
        says until when the fish may be fed, in the box."""
        from datetime import timedelta
        from farm.stock.dates import local_today
        tw01 = self.units['TW-01']
        line = self.lines('TW-01')[0]
        line['batch'].species.handling_rules.create(kind='transport', min_fasting_hours=1)
        tw01.plan_items.create(kind='transport', date=local_today(tw01) + timedelta(days=1), batch=line['batch'])
        self.assertEqual([bool(each['why']) for each in self.lines('TW-01')], [False])
        for screen in ('simple', 'detailed'):
            with self.subTest(screen=screen):
                card = self.flowing(screen, 'TW-01')
                self.assertEqual(len(re.findall(r'<span class="monitor-pip(?: is-\w+)?"></span>', card)), 4)
                box = next(node for node in Tree(card).root.walk() if 'monitor-meal-box' in node.classes)
                self.assertIn('until 23:00', box.text())                # ("… until 23:00")

    def test_a_point_other_than_the_middle_is_headed_by_its_own_status(self):
        """REVIEW-3 R3-L7, REVIEW-2 R2-H1's other branch: a point that is not the stocked unit's middle one is headed by
        its own status (farm.water.read.PointWater.status, a value that cannot be evaluated a warning): TW-01's side
        outlet with an oxygen past its critical limit a day and a half ago says Critical (an old critical still counts),
        its bottom drain with a fresh water whose NH₃-N the chemistry core refuses says Warning."""
        from datetime import timedelta
        tw01 = self.units['TW-01']
        water.record(self.admin, point=point_of(tw01, 'side_outlet'), measured_at=MOMENT - timedelta(hours=36),
                     source='manual', values={'oxygen_mg_l': Decimal('5')})
        water.record(self.admin, point=point_of(tw01, 'bottom_drain'), measured_at=MOMENT - timedelta(minutes=30),
                     source='manual', values={key: Decimal(value) for key, value in REFUSED.items()})
        card = self.flowing('detailed', 'TW-01')
        self.assertEqual(self.point_head(card, 'Side outlet'), ('critical', 'Critical'))
        self.assertEqual(self.point_head(card, 'Bottom drain'), ('warning', 'Warning'))

    def test_a_farms_own_template_keeps_its_layout(self):
        """REVIEW-1 M7, the coordinator's decision of 2026-12-06: the design's reading order is the built-in templates'
        only (Simple, Detailed, Operator view). A farm's own template that flows, and the designer's preview of it,
        keep the farm's layout: no part moves (render.flow_moves) and the rows are the template's (no in-design-order),
        the Detailed layout drawn as a farm's own keeping its treatments above its tasks."""
        from monitoring.cards import builtin
        card = self.preview(builtin.DETAILED_LAYOUT, 'TW-01', flowing=True)
        self.assertRegex(card, r'<article class="monitor-card [^"]* is-next"')
        self.assertNotIn('in-design-order', card)
        self.assertNotIn('monitor-fish-more', card.split('class="monitor-meal-box"')[1].split('<div class="w w-')[0])
        self.assertLess(card.find('class="w w-health'), card.find('class="w w-tasks'))

    def test_a_reader_who_may_not_read_the_feeding_or_the_tasks_keeps_the_templates_order(self):
        """REVIEW-1 L3: the design's order moves a part only where the person may read both parts. Without the feeding
        the fish's further figures stay under the fish; without the tasks the treatments stay in their place; each card
        says what the classic one says to the same person."""
        from monitoring import read
        rights = {source.name: source.permission.rpartition('.')[2] for source in read.SOURCES if source.permission}
        for left_out in (read.FEEDING, read.TASKS):
            with self.subTest(without=left_out):
                self.reader(*(right for name, right in rights.items() if name != left_out))
                classic, html = self.fragment(SCREENS['detailed'], look=''), self.fragment(SCREENS['detailed'])
                was, now, trees = cards_say(classic, self.norm), cards_say(html, self.norm), self.trees(html)
                for code in was:
                    self.assertSaysTheClassics(was[code], now[code], trees[code], f'without {left_out} {code}')
                card = self.flowing('detailed', 'TW-01')
                if left_out == read.FEEDING:
                    stock = next(node for node in Tree(card).root.walk() if 'monitor-stock' in node.classes)
                    self.assertTrue([node for node in stock.walk() if 'monitor-fish-more' in node.classes])
                else:
                    self.assertIn('class="w w-health', card)

    def test_the_desk_big_card_is_the_designs(self):
        """The owner's decision of 2026-12-04 ("the monitoring cards follow the design console's design, Big included"): on
        the desk the new look's Big card (monitoring/_card_big.html) is the design's, in the design's order: the head
        (the code, the name and department, the state), the reasons, the Deffeyes chart, the pH window at the water's
        alkalinity with the scale's ends and the water's pH under it, the values (the template's four tiles, then every
        other value of the middle point as a tile: a value a tile shows is said once in sight, its row is the table's
        for a screen reader), the boxes (what to dose, the other sampling points, the stock, each with its name) and the
        foot; in the three languages. A wall of Big cards, the pane and the classic look keep the fitted card."""
        order = ('class="monitor-card-head"', 'class="monitor-reasons"', 'class="w w-chart monitor-big-chart"',
                 'class="monitor-big-window"', 'class="monitor-big-values"', 'class="monitor-big-boxes"', ' data-basis>')
        for language in ('en', 'nb', 'tr'):
            articles = {self.norm(key[len('card:'):]): article
                        for key, article in _articles(self.fragment(SCREENS['big'], language=language)).items()}
            card = articles['TW-02']
            with self.subTest(language=language):
                places = [card.find(part) for part in order]
                self.assertNotIn(-1, places, dict(zip(order, places)))
                self.assertEqual(places, sorted(places))
                caption = re.search(r'<p class="monitor-big-caption">([^<]*)</p>', card).group(1)
                self.assertIn('meq/L', caption)
                self.assertRegex(caption, r'\d')
                self.assertEqual(len(re.findall(r'<p class="monitor-big-scale">(?:<span>[^<]+</span>){3}</p>', card)), 1)
                self.assertIn('<svg class="monitor-ph-window', card)
                self.assertEqual(card.count('class="w w-value monitor-big-tile"'), 4)
                self.assertGreaterEqual(len(re.findall(r'role="row" data-bound>', card)), 3)
                for box in ('points', 'stock'):
                    self.assertRegex(card, rf'class="w w-{box} monitor-big-box"><section [^>]*aria-labelledby="[^"]*-name"><h4 ')
        # (a card whose chart cannot be drawn, TW-05 with no alkalinity, says why in the chart's place, once: no pH window
        # under it; an empty unit, TW-07, has no chart and no window)
        articles = {self.norm(key[len('card:'):]): article for key, article in _articles(self.fragment(SCREENS['big'])).items()}
        self.assertIn('monitor-big-chart', articles['TW-05'])
        for code in ('TW-05', 'TW-07'):
            self.assertNotIn('monitor-big-window', articles[code], code)
        # (a value measured at another point names it on its row: such a row is never for a screen reader only; the
        # place of another value that decided a bound one is that value's, said in the tile too)
        places = 0
        for code, article in articles.items():
            self.assertNotRegex(article, r'role="row" data-bound>(?:(?!role="row"|monitor-decided-words).)*monitor-row-place',
                                code)
            places += len(re.findall(r'role="row">(?:(?!role="row"|monitor-decided-words).)*monitor-row-place', article))
        self.assertGreater(places, 0)           # (TW-16's values measured at its test outlet: rows in sight)
        # the classic look, a wall of Big cards and the pane: the fitted card
        focus = {**SCREENS['small'], 'focus': str(self.units['TW-02'].pk)}
        for where, html in (('classic', self.fragment(SCREENS['big'], look='')), ('wall', self.fragment(SCREENS['wall-big'])),
                            ('pane', self.ask(PANE, focus).content.decode())):
            with self.subTest(where=where):
                self.assertNotIn(' is-big"', html)
                self.assertIn(' data-fill', html)

    def test_the_ph_windows_scales_are_read_where_the_design_draws_it(self):
        """The design's Big card draws the pH window under its chart, which the built-in Big template has no widget for:
        its scales are read where the desk's new look asks (resolve.Choice.scales: monitoring/views.py big_by_design),
        one query for the screen, and nowhere else (a wall of Big cards and the classic look read none)."""
        from dataclasses import replace
        from monitoring import read
        from monitoring.cards import builtin
        unit = [self.units['TW-02']]
        choice = read.resolve.Choice(view=builtin.BIG)
        self.assertEqual(read.cards(unit, self.admin, choice, read.ALL)[0].ph_scale, ())
        self.assertEqual(len(read.cards(unit, self.admin, replace(choice, scales=True), read.ALL)[0].ph_scale), 2)

    def test_the_design_big_card_says_each_values_age_and_old_in_sight(self):
        """REVIEW-1 M2, the coordinator's decision of 2026-12-05 (ISA-101): under each of the template's values the
        design's Big card says in sight where it came from and how old it is, as the design shows it ("sensor · 40 s"),
        and "old" beside its label whenever the value is old. What the value's row says of its age and of "old" (the
        row is for a screen reader there, data-bound: the value is said once in sight) is never said to a screen reader
        only: its tile says it outside a screen reader's own words, its source and its age, and "old", with no sr-only
        between the tile and them. And no rule of the sheets hides any of a tile's label on this card: the fitted card's
        one-line label (max-height: 1lh, the rest wrapped out of sight) is the fitted card's only; it hid TW-08's "old"
        behind the saturation that carries its alarm (REVIEW-2 R2-L2: this test now fails on the head before M2). The
        browser test holds each of them in sight (frontend/test/monitoring.pages.ts designBig)."""
        from collections import Counter
        sheets = ''.join((Path(settings.BASE_DIR) / 'static' / 'css' / name).read_text(encoding='utf-8')
                         for name in ('monitor.css', 'monitor-next.css'))
        for selector, body in re.findall(r'([^{}]+)\{([^{}]*)\}', re.sub(r'/\*.*?\*/', '', sheets, flags=re.S)):
            if 'max-height' in body and 'dt' in selector:
                self.assertNotIn('is-big', selector, 'a rule hides the end of a tile label on the design Big card')
        olds = 0
        for language in ('en', 'nb', 'tr'):
            for key, article in _articles(self.fragment(SCREENS['big'], language=language)).items():
                code = self.norm(key[len('card:'):])
                rows = re.findall(r'<div class="tw:contents" role="row" data-bound>(.*?)</div>', article, re.S)
                tiles = re.findall(r'<div class="w w-value monitor-big-tile">(.*?)</dl>', article, re.S)
                ages = Counter(re.sub(r'<[^>]+>', '', row).replace('\xa0', ' ').rsplit(' · ', 1)[-1].strip() for row in rows)
                shown = Counter(re.findall(r'<span class="monitor-under-own">[^<]* · ([^<]*)</span>',
                                                   ''.join(tiles).replace('\xa0', ' ')))
                old = sum('data-old' in row for row in rows)
                said = sum(bool(re.search(r'<dt [^>]*>(?:(?!</dt>).)*data-old', tile, re.S)) for tile in tiles)
                tree = [node for node in Tree(article).root.walk() if 'monitor-big-tile' in node.classes]
                hidden = []
                for tile in tree:
                    for node in tile.walk():
                        if 'monitor-under-own' in node.classes or 'data-old' in node.attrs:
                            up = node
                            while up is not None and up is not tile:
                                if 'sr-only' in up.classes:
                                    hidden.append(node.text())
                                up = up.parent
                            if 'monitor-under-own' in node.classes:
                                self.assertRegex(node.text().strip(), r'^\S.* · \S', f'{code}: a tile says no source or no age')
                with self.subTest(language=language, card=code):
                    self.assertEqual(ages - shown, Counter(), 'an age said to a screen reader only')
                    self.assertGreaterEqual(said, old, '"old" said to a screen reader only')
                    self.assertEqual(hidden, [], 'a source, an age or "old" of a tile for a screen reader only')
                olds += old
        self.assertGreater(olds, 0)             # (the Big screen has old values in rows its tiles show: TW-04, TW-08)

    def says_the_classics(self, classic, new, where):
        """Every card of `new` (the new look) says what the same card of `classic` (the classic look) says: the parity
        test's rule (the words that count the reasons a fitted card folds aside: UNFOLDED)."""
        classic, new = cards_say(UNFOLDED.sub('', classic), self.norm), cards_say(new, self.norm)
        self.assertEqual(list(new), list(classic), where)
        for code, was in classic.items():
            with self.subTest(where=where, card=code):
                for part in ('state', 'reasons', 'pairs', 'links'):
                    self.assertEqual(new[code][part], was[part], f'{where} {code}: {part}')
                self.assertEqual(multiset_missing(was['texts'], new[code]['texts']), [], f'{where} {code}: texts gone')
                self.assertEqual(multiset_missing(was['titles'], new[code]['titles']), [], f'{where} {code}: titles gone')

    def reader(self, *codenames):
        """Signs in a person with only these rights."""
        from django.contrib.auth.models import Group, Permission
        name = f'test.reader{len(get_user_model().objects.all())}'
        person = get_user_model().objects.create_user(name, f'{name}@example.com')
        group = Group.objects.create(name=f'Test {name}')
        group.permissions.set(Permission.objects.filter(codename__in=codenames))
        person.groups.add(group)
        self.client.force_login(person)
        return person

    def test_the_design_big_card_says_a_withdrawal_a_source_that_failed_and_what_a_person_may_not_read(self):
        """REVIEW-1 M5: the states the Big screen of the test world does not have, drawn through the design's Big card
        on the desk, each saying what the classic card says (the parity test's rule): a medicine withdrawal in force
        (its chip with the first day of harvest), a source that could not be read ("Could not be read:
        Deffeyes chart", its widgets "no data"), and a person who may read the stock but not the water (each of the
        water's widgets "Water: not shown to you", nothing of the water read or drawn)."""
        from datetime import timedelta
        from unittest import mock

        from farm.handling.withdrawal import WithdrawalBlock
        from farm.stock.dates import local_today
        from monitoring import read
        from monitoring.cards import builtin
        unit = self.units['TW-02']
        fish = read.cards([unit], self.admin, read.resolve.Choice(view=builtin.BIG), read.ALL)[0].stock.shares[0].batch
        until = local_today(unit) + timedelta(days=5)
        block = WithdrawalBlock(batch=fish, until=until, approximate=False, reason='Treated.', source=None)
        with mock.patch('farm.handling.withdrawal._providers', [lambda units, day: {unit.pk: [block]}]):
            classic, new = self.fragment(SCREENS['big'], look=''), self.fragment(SCREENS['big'])
        self.says_the_classics(classic, new, 'withdrawal')
        card = _articles(new)[f'card:{unit.pk}']
        self.assertIn(' is-big"', card)
        chip = re.search(r'<span class="monitor-withdrawal" title="([^"]*)">([^<]*)</span>', card)
        self.assertEqual(chip.group(2), f'Withdrawal · harvest from {until:%d.%m}')
        self.assertIn(fish.code, chip.group(1))
        with mock.patch.dict(read.FAILED_AT, clear=True), \
                mock.patch.object(read.water_calculation, 'charts_of', side_effect=RuntimeError('core')), \
                self.assertLogs('monitoring.read', 'ERROR'):
            classic, new = self.fragment(SCREENS['big'], look=''), self.fragment(SCREENS['big'])
        self.says_the_classics(classic, new, 'failed')
        card = _articles(new)[f'card:{unit.pk}']
        self.assertIn('<p class="monitor-failed" role="status">Could not be read: Deffeyes chart</p>', card)
        self.assertRegex(card, r'class="w w-chart monitor-big-chart"><p class="monitor-hidden">no data</p>')
        self.assertNotIn('monitor-big-window', card)
        self.reader('view_stockoperation')
        with mock.patch.object(read.water_calculation, 'charts_of') as charts:
            classic, new = self.fragment(SCREENS['big'], look=''), self.fragment(SCREENS['big'])
        charts.assert_not_called()
        self.says_the_classics(classic, new, 'without the water')
        card = _articles(new)[f'card:{unit.pk}']
        self.assertGreaterEqual(card.count('>Water: not shown to you</p>'), 3)
        self.assertNotIn('monitor-big-window', card)
        self.assertNotIn('role="row"', card)

    def preview(self, layout, code, look=ui.NEXT, flowing=False):
        """The designer's preview of a full-height `layout` (the built-in Big card's measure; `flowing`: none, a card that
        flows) for `code`'s unit."""
        from monitoring.cards import builtin
        if look == ui.NEXT:
            self.client.cookies[ui.COOKIE] = ui.NEXT
        else:
            self.client.cookies.pop(ui.COOKIE, None)
        response = self.client.post(reverse('monitoring:cardtemplate_preview'),
                                    json.dumps({'unit': str(self.units[code].pk), 'layout': layout,
                                                'measure': None if flowing else list(builtin.BIG_MEASURE)}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertTrue(answer['html'], answer['problems'])             # (a layout the validator refuses draws nothing)
        return answer['html']

    def test_the_designers_preview_draws_what_the_desk_draws(self):
        """REVIEW-1 M4: the designer's preview of a full-height template draws the card the desk draws (in the new look
        the design's Big card, its pH window read and drawn under the chart; in the classic look the fitted card), and
        a template's own pH window, which the design's Big card draws under the chart, says what the classic card says
        when it cannot be drawn: "The pH window cannot be drawn: …" where the chart cannot be worked out (TW-05, no
        alkalinity: M4 (b), it was said nowhere), "no data" where the chart's source could not be read, "Water: not
        shown to you" to a person who may not read the water; each the classic preview's words."""
        from unittest import mock

        from monitoring import read
        from monitoring.cards import builtin
        new = self.preview(builtin.BIG_LAYOUT, 'TW-02')
        self.assertRegex(new, r'<article class="monitor-card monitor-critical is-big"[^>]* data-preview[ >]')
        self.assertIn('<svg class="monitor-ph-window', new)
        self.assertNotIn('no scale is set', new)
        self.assertNotIn('monitor-water-link', new)                         # a preview links no water page
        classic = self.preview(builtin.BIG_LAYOUT, 'TW-02', look='')
        self.assertNotIn(' is-big"', classic)
        self.assertIn(' data-fill', classic)
        self.says_the_classics(classic, new, 'the built-in Big')
        # a farm's full-height template with a pH window of its own (at its largest, 12 by 3) and no chart
        layout = {**builtin.BIG_LAYOUT, 'widgets': [
            {**widget, 'type': 'ph_window', 'h': 3} if widget['type'] == 'chart' else widget
            for widget in builtin.BIG_LAYOUT['widgets']]}
        new, classic = self.preview(layout, 'TW-05'), self.preview(layout, 'TW-05', look='')
        self.assertIn('The pH window cannot be drawn: ', classic)
        self.assertRegex(new, r'<div class="monitor-big-window"><p class="monitor-ph-refused" title="[^"]*">The pH window cannot be drawn: ')
        self.says_the_classics(classic, new, 'its own window, refused')
        new, classic = self.preview(layout, 'TW-02'), self.preview(layout, 'TW-02', look='')
        self.assertIn('<svg class="monitor-ph-window', new)
        self.says_the_classics(classic, new, 'its own window')
        with mock.patch.dict(read.FAILED_AT, clear=True), \
                mock.patch.object(read.water_calculation, 'charts_of', side_effect=RuntimeError('core')), \
                self.assertLogs('monitoring.read', 'ERROR'):
            new, classic = self.preview(layout, 'TW-02'), self.preview(layout, 'TW-02', look='')
        self.assertRegex(new, r'<div class="monitor-big-window"><p class="monitor-hidden">no data</p>')
        self.says_the_classics(classic, new, 'its own window, its source failed')
        self.reader('view_stockoperation', 'change_cardtemplate')
        new, classic = self.preview(layout, 'TW-02'), self.preview(layout, 'TW-02', look='')
        self.assertRegex(new, r'<div class="monitor-big-window"><p class="monitor-hidden[^"]*">Water: not shown to you</p>')
        self.says_the_classics(classic, new, 'its own window, the water not to be read')

    def big_card(self, surface, code, language, look=ui.NEXT):
        """The markup of `code`'s Big card on a surface: the pane, a wall of Big cards, the desk's Big screen."""
        if surface == 'pane':
            return self.ask(PANE, {**SCREENS['small'], 'focus': str(self.units[code].pk)}, look=look,
                            language=language).content.decode()
        articles = _articles(self.fragment(SCREENS['wall-big' if surface == 'wall' else 'big'], look=look, language=language))
        return next(article for key, article in articles.items() if self.norm(key[len('card:'):]) == code)

    def test_a_big_card_folds_only_its_notes_never_an_alert(self):
        """Where a Big card is drawn at the size of its place (the pane, a wall), its reasons hold LINES (render.fold):
        an alert (a critical, warning or no-recent-data card's reason) is never folded while the card holds it, and past
        that the card says how many more in words, as a LINK to the unit's page, where every one is said with its value
        and its limit (the owner's decision on REVIEW-FINAL F2: "see the band" promised what the band never showed);
        notes fold into "+N". What the card holds is fewer where its water's rows take room from the chart
        (render.water_lines) and where its template's chart has less to give (render.fold). Its reasons are a region of
        their own as many lines as the fold shows (rl-N). TW-14: five criticals, all; TW-15: ten, folded; TW-16: five
        of two lines each, folded; TW-11: notes, "+N". In BOTH LOOKS (REVIEW-FINAL F10: the classic Big card on a wall
        ran a long reason past its edge and pushed its grid: it folds the same way now), in the pane, on a wall and on
        the desk (whose card flows and shows every one: the words are there for the sheet to show where it is fitted),
        in the three languages."""
        units = reverse('farm:production_units')
        for look in (ui.NEXT, ''):
            for surface in ('pane', 'wall', 'desk'):
                for language in ('en', 'nb', 'tr'):
                    for code in ('TW-11', 'TW-14', 'TW-15', 'TW-16'):
                        card = self.big_card(surface, code, language, look)
                        if surface == 'desk' and look:
                            # (the design's Big card on the desk, the new look's: it flows and shows every reason,
                            # nothing folded, no words for a fold: the owner's decision of 2026-12-04)
                            region = re.search(r'<ul class="monitor-reasons" role="list">(.*?)</ul>', card, re.S)
                            with self.subTest(look='next', surface=surface, language=language, card=code):
                                self.assertEqual(region.group(1).count('<li'), {'TW-14': 5, 'TW-15': 10, 'TW-16': 6}.get(
                                    code, region.group(1).count('<li')))
                                self.assertNotIn(' data-more', region.group(1))
                                self.assertNotIn('monitor-reasons-more', card)
                            continue
                        region = re.search(r'<ul class="monitor-reasons ([^"]*)"[^>]*>(.*?)</ul>', card, re.S)
                        items = region.group(2).count('<li ')
                        shown = items - region.group(2).count(' data-more')
                        link = MORE.search(card)
                        more = re.search(r'<p class="monitor-reasons-more([^"]*)"[^>]*>(?:<span aria-hidden="true">([^<]*)</span>)?',
                                         card)
                        with self.subTest(look=look or 'classic', surface=surface, language=language, card=code):
                            self.assertRegex(region.group(1), r'\brl-\d+\b')
                            self.assertNotIn('see the band', card)
                            if code == 'TW-14':
                                self.assertEqual((items, shown), (5, 5))
                                # (its words there for the page's guard to show where a place holds fewer: REVIEW-FINAL-2 N3)
                                self.assertRegex(card, r'<p class="monitor-reasons-more[^"]*"[^>]* hidden[ >]')
                            elif code == 'TW-11':
                                self.assertLess(shown, items)
                                self.assertIsNone(link)
                                self.assertEqual(more.group(2), f'+{items - shown}')
                            else:
                                self.assertEqual(items, 10 if code == 'TW-15' else 6)
                                self.assertGreaterEqual(shown, 1)
                                self.assertLess(shown, items)
                                self.assertIn(' is-alert', more.group(1))
                                self.assertEqual(link.group(1), f'{units}?unit={self.units[code].pk}')
                                self.assertEqual(link.group(2), _more_alerts(items - shown, language))

    def test_the_unit_page_says_every_alert_a_card_folds_with_its_value_and_limit(self):
        """The owner's decision on REVIEW-FINAL F2: the link of a card's folded alerts leads to the unit's page
        (Production units, its drawer open), whose Water section says every reason of the card with its value and its
        limits. TW-15's ten criticals, every one of them, in both looks: the reason's parameter, the value it is past
        and the bound (render's short form) are on the unit's row there."""
        from monitoring.tests.golden import Tree
        for look in (ui.NEXT, ''):
            card = self.big_card('pane', 'TW-15', 'en', look)
            href = MORE.search(card).group(1)
            page = self.ask(href.split('?')[0], dict(part.split('=') for part in href.split('?')[1].split('&')),
                            look=look).content.decode()
            rows = {}
            for node in Tree(page).root.walk():
                if node.tag == 'tr' and 'water-drawer' in (node.parent.parent.classes if node.parent and node.parent.parent else []):
                    head = next((each for each in node.children if not isinstance(each, str) and each.tag == 'th'), None)
                    if head is not None:
                        rows[' '.join(head.text().split())] = ' '.join(node.text().split())
            reasons = re.findall(r'<li [^>]*><span class="monitor-shape[^>]*></span><span class="tw:font-semibold">([^<]*)</span>'
                                 r'<span class="tw:text-ink-2">· ([^<]*)</span><span class="sr-only"> \((.*?)\)</span>',
                                 card)
            with self.subTest(look=look or 'classic'):
                self.assertEqual(len(reasons), 10, reasons)
                for figure, bound, reason in reasons:
                    label = reason.rsplit(': ', 1)[0]
                    row = next((text for head, text in rows.items() if head.startswith(label)), None)
                    self.assertIsNotNone(row, f'{label} not on the unit page: {list(rows)}')
                    self.assertIn(figure.split()[-1], row, f'{label}: the value')
                    self.assertIn(bound.split()[-1], row, f'{label}: the limit')

    def test_the_unit_page_says_where_an_alert_was_decided(self):
        """REVIEW-FINAL-2 N1: the unit's page the folded alerts link to heads its Water section with the card's own
        reasons, built by the same rule from the same read (monitoring/read.py card_reasons: the card's own state), so
        the card and the page can never disagree: each in one element, its parameter, the value past the bound, the
        point it was taken at and the bound. Its rows say the value that decided a status visibly, with its point
        ("worst 20.0 · sample", the TT-01 tile's one mechanism: farm/templatetags/water.py decided), and the middle
        point's own value never wears a critical colour that is not its own; a value measured only at another point
        names that point visibly. TW-16 (its side outlet decides five criticals and alone measures its TGP), both looks."""
        from monitoring.tests.golden import Tree
        for look in (ui.NEXT, ''):
            card = self.big_card('pane', 'TW-16', 'en', look)
            folded = re.findall(r'<li [^>]* data-more><span class="monitor-shape[^>]*></span><span class="tw:font-semibold">([^<]*)</span>'
                                r'<span class="tw:text-ink-2">· ([^<]*)</span>', card)
            href = MORE.search(card).group(1)
            page = self.ask(href.split('?')[0], dict(part.split('=') for part in href.split('?')[1].split('&')),
                            look=look).content.decode()
            nodes = list(Tree(page).root.walk())

            def spans(node, name):
                return ' '.join(' '.join(each.text().split()) for each in node.walk() if name in each.classes)
            reasons = [node for node in nodes if node.tag == 'li' and 'wq-reason' in node.classes]
            with self.subTest(look=look or 'classic'):
                self.assertTrue(folded)
                self.assertEqual(len(reasons), 6, [node.text() for node in reasons])
                for figure, bound in folded:
                    name, place, value = _brief_parts(figure)
                    match = [node for node in reasons if spans(node, 'wq-reason-value') == value and place
                             and place in spans(node, 'wq-reason-place') and spans(node, 'wq-reason-bound') == f'· {bound}']
                    self.assertEqual(len(match), 1, f'{figure} · {bound}')
                rows = {' '.join(next(each for each in node.children if not isinstance(each, str) and each.tag == 'th').text().split()): node
                        for node in nodes if node.tag == 'tr' and any(not isinstance(each, str) and each.tag == 'th' for each in node.children)}
                temperature = next(node for head, node in rows.items() if head.startswith('Temperature (°C)'))
                decided = spans(temperature, 'wq-decided')
                self.assertIn(_worst('20.0', 'sample', 'en'), decided)
                self.assertIn('Test outlet sump', decided)
                cell = next(each for each in temperature.walk() if each.tag == 'td')
                self.assertNotIn('wq-critical', cell.classes)
                gas = next(node for head, node in rows.items() if head.startswith('Total gas pressure'))
                self.assertIn('Test outlet sump', spans(gas, 'wq-at'))

    def unit_page(self, code, look):
        """The unit's page the card's "N more alerts" opens: Production units with the unit's drawer open."""
        return self.ask(reverse('farm:production_units'), {'unit': str(self.units[code].pk)}, look=look).content.decode()

    def test_the_unit_page_names_every_alert_its_card_counts(self):
        """REVIEW-FINAL-3 F3-2: the unit's page the card's "N more alerts" opens heads with EVERY reason the card says, by
        the card's own read (monitoring.read.card_reasons: the card's state, its rungs, its silent oxygen, what cannot be
        evaluated, no recent data, Over capacity, Weigh now; never a data-quality note), so the count on the card is the
        alerts the page names. TW-12: its pH and its oxygen that has no fresh value (critical, owner's rule of
        2026-11-23: the card's "1 more alert"), and the units with many alerts, a blind one, an old critical; both looks."""
        for look in (ui.NEXT, ''):
            for code in ('TW-12', 'TW-04', 'TW-08', 'TW-14', 'TW-15', 'TW-16', 'TT-01'):
                card = self.big_card('pane', code, 'en', look)
                region = re.search(r'<ul class="monitor-reasons [^"]*"[^>]*>(.*?)</ul>', card, re.S).group(1)
                reasons = len(re.findall(r'<li [^>]*>', region)) - len(re.findall(r'<li [^>]* data-note', region))
                page = self.unit_page(code, look)
                named = re.findall(r'<li class="wq-reason[^"]*">(.*?)</li>', page, re.S)
                with self.subTest(look=look or 'classic', card=code):
                    self.assertEqual(len(named), reasons, named)
                    if code == 'TW-12':
                        said = ' '.join(re.sub(r'<[^>]+>', ' ', each) for each in named)
                        self.assertIn('oxygen', said.lower())
                        self.assertIn('no recent data', said)

    def test_a_value_its_own_limits_judge_keeps_its_own_colour_everywhere_on_the_screen(self):
        """REVIEW-FINAL-3 F3-3 (the owner's TT-01 rule, one rule): the same quantity's twin beside a tile's label (TT-01's
        O₂ %: no limit of its own put it past) and the Production units list's values (TW-16's 13.0 and 9.00, which its
        side outlet's values decided) never wear a critical colour that is not their own; the deciding value is said
        beside them. Both looks."""
        for look in (ui.NEXT, ''):
            card = self.big_card('pane', 'TT-01', 'en', look)
            oxygen = next(tile for tile in re.findall(r'<div class="w w-value [^"]*">(.*?)</dl>', card, re.S) if 'O₂' in tile)
            label = re.search(r'<dt class="([^"]*)"', oxygen).group(1)
            page = self.unit_page('TW-16', look)
            with self.subTest(look=look or 'classic'):
                self.assertNotIn('tw:text-crit-text', label)
                if look:
                    # (the new look's list is an island: its rows are props, farm/stock/units_next.py value_cell)
                    start = page.index('"TW-16"')
                    row = page[start:page.index('"TX-01"', start)]
                    self.assertTrue('worst 20.0 · sample' in row or 'worst 20.0 \\u00b7 sample' in row, row[:400])
                    # (in the decided status's tone, as the classic list's line: REVIEW-FINAL-5 F5-6)
                    self.assertRegex(row, r'"alert": \{"kind": "critical", "text": "worst 20\.0')
                    self.assertNotRegex(row, r'"critical"[^}]*"13\.0"')
                else:
                    row = re.search(r'<tr[^>]*>(?:(?!</tr>).)*?>TW-16<.*?</tr>', page, re.S).group(0)
                    self.assertNotRegex(row, r'<span class="ui-value" data-status="critical"')  # (its value cells; the unit's own chip is critical)
                    self.assertIn(_worst('20.0', 'sample', 'en'), re.sub(r'<[^>]+>', '', row))

    def test_the_drawer_heads_with_the_cards_alerts_outside_its_water(self):
        """REVIEW-FINAL-4 F4-4: the alerts the card counts (Over capacity and Weigh now among them, never only the
        water's) head the drawer in a section of their own, "Alerts", not under the Water heading and its water-only
        status; a person who may not read the water sees the alerts their own card counts there too."""
        from django.contrib.auth.models import Permission
        from farm.feeding import services as feeding_services
        from farm.stock import services as stock_services
        Tank.objects.filter(pk=self.units['TW-01'].pk).update(max_density_kg_m3=Decimal('0.1'))      # over capacity
        for look in (ui.NEXT, ''):
            page = self.unit_page('TW-01', look)
            alerts = re.search(r'<section class="drawer-section drawer-alerts"[^>]*>(.*?)</section>', page, re.S)
            with self.subTest(look=look or 'classic'):
                self.assertIsNotNone(alerts, 'no Alerts section')
                self.assertIn('Over capacity', alerts.group(1))
                water = re.search(r'<section class="drawer-section">\s*<h3>Water .*?</section>', page, re.S).group(0)
                self.assertNotIn('wq-reason', water)
        person = get_user_model().objects.create_user('no-water-reader', password='x')
        for permission in (stock_services.VIEW, feeding_services.VIEW):
            person.user_permissions.add(Permission.objects.get(codename=permission.split('.')[1]))
        self.client.force_login(person)
        try:
            page = self.client.get(reverse('farm:production_units'), {'unit': str(self.units['TW-01'].pk)}).content.decode()
            card = self.client.get(PANE, {**SCREENS['small'], 'focus': str(self.units['TW-01'].pk)}).content.decode()
        finally:
            self.client.force_login(self.admin)
        self.assertIn('Over capacity', card)
        alerts = re.search(r'<section class="drawer-section drawer-alerts"[^>]*>(.*?)</section>', page, re.S)
        self.assertIsNotNone(alerts, 'a person who may not read the water: no Alerts section')
        self.assertIn('Over capacity', alerts.group(1))

    def test_the_drawers_alerts_are_read_within_a_budget_and_a_failure_says_so(self):
        """REVIEW-FINAL-4 F4-3: the drawer reads the card's alerts with an empty layout (only the roll-up's sources:
        no template, no chart, no tasks), within a budget of statements, the same alerts as the card's own template's
        read; a read that fails says "The alerts could not be read." in the drawer, never nothing, never a 500."""
        from unittest import mock
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from django.utils import timezone
        from farm.stock import read as stock_read
        from monitoring import read
        unit = self.units['TW-16']
        with stock_read.read_once(), CaptureQueriesContext(connection) as cheap:              # as a page reads them
            said = read.card_reasons(unit, self.admin, timezone.now())
        whole = read.cards([unit], self.admin, read.resolve.Choice(), read.ALL, timezone.now())[0].state
        self.assertEqual([str(reason) for _key, reason in said], [str(reason) for reason in whole.reasons])
        # (46 statements measured at TW-16: the roll-up's sources alone, stock, feeding, water, events, the withdrawals
        # and the clocks; the read with the unit's own Big template was 53, with its chart and its tasks; 49 since the
        # withdrawal's days are read from the system the unit was in then: farm.loops.changed_since, FAC-1; 51 since
        # the feeding is read back from the days it is asked for, which asks what fish are there first; 53 since the
        # withdrawal is read back from the fish asked: farm.stock.read.Spans; 55 since the species a sample's limits are
        # judged by are read of its own days: farm.water.read.SpeciesBook)
        self.assertLessEqual(len(cheap), 55, '\n'.join(query['sql'][:120] for query in cheap.captured_queries))
        for failure in (read.Unavailable('water'), RuntimeError('broken')):
            with self.subTest(failure=type(failure).__name__), mock.patch.object(read, 'cards', side_effect=failure):
                if isinstance(failure, RuntimeError):
                    # (a failure nothing else logs is logged here, with its traceback: REVIEW-FINAL-5 F5-7)
                    with self.assertLogs('monitoring.read', 'ERROR') as logged:
                        answer = self.client.get(reverse('farm:production_units'), {'unit': str(unit.pk)})
                    self.assertIn('could not be read', logged.output[0])
                    self.assertIn('RuntimeError: broken', logged.output[0])
                else:
                    answer = self.client.get(reverse('farm:production_units'), {'unit': str(unit.pk)})
                self.assertEqual(answer.status_code, 200)
                self.assertIn('The alerts could not be read.', answer.content.decode())

    def test_the_whole_drawer_is_read_within_a_budget(self):
        """REVIEW-FINAL-5 F5-3: the whole page with a unit's drawer open is read within a budget of statements, for a unit
        with several points and values decided at another (TW-16) and for an empty one (TW-07): the drawer's alerts and
        its water among its other sections, never a read per value."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        for code, budget in (('TW-16', BUDGET_DRAWER_STOCKED), ('TW-07', BUDGET_DRAWER_EMPTY)):
            self.ask(reverse('farm:production_units'), {'unit': str(self.units[code].pk)}, look='')     # (warm caches)
            with CaptureQueriesContext(connection) as seen:
                self.ask(reverse('farm:production_units'), {'unit': str(self.units[code].pk)}, look='')
            with self.subTest(unit=code):
                self.assertLessEqual(len(seen), budget, f'{code}: {len(seen)} statements')

    def test_a_decided_value_keeps_the_judgement_worst_fresh_gave_it(self):
        """REVIEW-FINAL-3 F3-4: the colour a value keeps where another fresh value decided its status is the judgement
        worst_fresh found on it before the deciding value overwrote it (`Reading.own_judged`), never a second reading of
        its bounds: an oxygen judged a warning through its other unit, or a value that cannot be evaluated, keeps that
        though its own figure is past no bound of its own."""
        import dataclasses
        from farm.templatetags.water import decided
        from farm.water import read as water_read
        from farm.water.evaluate import Status
        middle = water_read.unit_water([self.units['TW-16']])[self.units['TW-16'].pk]
        shown = next(reading for reading in middle.readings.values() if reading.code == 'temperature_c')
        self.assertIsNotNone(shown.worse)
        self.assertEqual((shown.own_judged, decided(shown).own), (str(Status.OK), str(Status.OK)))
        self.assertIsNone(water_read.past_bound(shown))
        for own in (Status.WARNING, Status.UNEVALUATED):
            again = dataclasses.replace(shown, judged=own, status=own, worse=None, own_judged='', note='')
            water_read.worst_fresh(again, [shown.worse])
            with self.subTest(own=str(own)):
                self.assertEqual(again.own_judged, str(own))
                self.assertEqual((decided(again).own, decided(again).status), (str(own), str(Status.CRITICAL)))

    def test_a_chart_without_its_safe_zone_says_safe_zone_once(self):
        """The owner's nit on round 9: TW-01's chart said "No safe zone: Safe zone: not drawn without the TAN.", the zone
        twice: the core's own sentence already names it; en, nb and tr."""
        words = {'en': 'safe zone', 'nb': 'trygg', 'tr': 'güvenli bölge'}
        for language in ('en', 'nb', 'tr'):
            card = self.big_card('pane', 'TW-01', language)
            said = re.sub(r'<[^>]+>', '', re.search(r'<figcaption[^>]*>(.*?)</figcaption>', card, re.S).group(1)).strip()
            with self.subTest(language=language):
                self.assertEqual(said.lower().count(words[language]), 1, said)

    def test_a_value_measured_at_another_point_names_it_on_the_card(self):
        """REVIEW-FINAL-3 F3-8: a value of the card's water measured only at another point (TW-16's TGP, at its side
        outlet) names that point on the card's own row, as its reason does; both looks."""
        for look in (ui.NEXT, ''):
            card = self.big_card('pane', 'TW-16', 'en', look)
            row = re.search(r'role="rowheader"[^>]*>TGP \(%\)</span>(.*?)</div>', card, re.S).group(1)
            with self.subTest(look=look or 'classic'):
                self.assertIn('Test outlet sump', re.sub(r'<[^>]+>', '', row))

    def test_a_value_another_fresh_value_decided_says_so(self):
        """The owner's decision of 2026-11-29 (TT-01): where a tile's status is decided by another fresh value than the one
        it shows (the worst fresh value decides: owner's P2), the tile says so in words a wall can show, "worst 5.00 ·
        sample", in the decided status's tone, and its own figure keeps its own colour; never where the shown value is
        itself the worst (TW-02). On a Big card (the pane, a wall) and a Small one (a wall, the desk: there the words
        close its one line), in both looks and three languages."""
        for look in (ui.NEXT, ''):
            for language in ('en', 'nb', 'tr'):
                for where, card in (('pane', self.big_card('pane', 'TT-01', language, look)),
                                    ('wall', self.big_card('wall', 'TT-01', language, look)),
                                    ('small', next(article for key, article in _articles(self.fragment(SCREENS['wall'], look=look, language=language)).items()
                                                   if self.norm(key[len('card:'):]) == 'TT-01')),
                                    ('calm', self.big_card('pane', 'TW-02', language, look))):
                    tiles = re.findall(r'<div class="w w-value [^"]*">(.*?)</dl>', card, re.S)
                    oxygen = next(tile for tile in tiles if 'monitor-label' in tile and 'O₂' in tile)
                    with self.subTest(look=look or 'classic', language=language, where=where):
                        if where == 'calm':
                            self.assertNotIn('monitor-decided', card)
                            continue
                        self.assertRegex(oxygen, r'<dd class="monitor-decided [^"]*tw:text-crit-text[^"]*">')
                        if language == 'en':
                            self.assertIn(_worst('5.00', 'sample', 'en'), re.sub(r'<[^>]+>', '', oxygen))
                        self.assertIn('class="monitor-under-decided', oxygen)
                        figure = re.search(r'<b class="([^"]*)"[^>]*>(?:<span[^>]*></span>)?([^<]*)</b>', oxygen)
                        self.assertEqual(figure.group(2), '8.40' if language == 'en' else '8,40')
                        self.assertNotIn('tw:text-crit-text', figure.group(1))

    def test_the_chart_of_a_full_height_card_is_the_one_that_gives_way(self):
        """The chart of a full-height card says the least height it gives way to (cm-49, half units: the catalogue's
        give_units), its other widgets none: the reasons take their room from the chart first (the browser test holds a
        value's tile and a reason uncut, and the chart a quarter of a line above that height), in both looks
        (REVIEW-FINAL F10)."""
        for look in (ui.NEXT, ''):
            articles = {self.norm(key[len('card:'):]): article
                        for key, article in _articles(self.fragment(SCREENS['wall-big'], look=look)).items()}
            for code in ('TW-02', 'TW-15', 'TW-16'):
                with self.subTest(look=look or 'classic', card=code):
                    self.assertEqual(re.findall(r'class="w w-(\w+) [^"]*\bcm-(\d+)\b', articles[code]), [('chart', '49')])

    def test_many_alerts_and_more_values_than_a_column_of_rows(self):
        """REVIEW-FINAL F9: TW-15 has more alerts than its card holds AND more water values than WATER_ROWS: its card is
        in the pane and on the walls of the browser test, every surface, size and language."""
        from monitoring.cards.render import WATER_ROWS
        card = self.big_card('pane', 'TW-15', 'en')
        self.assertGreater(len(re.findall(r'role="rowheader"', card)), WATER_ROWS)
        self.assertIn('TW-15', PANES)

    def test_a_small_card_says_its_worst_alert_and_how_many_more(self):
        """A Small card stays one line (render.fold, 'small'): its worst reason by name and, when there are more alerts,
        how many in words in the card's tone ("4 more alerts"), never a bare "+N", in both looks, as a link to the
        unit's page (the owner's decision on REVIEW-FINAL F2); its notes still fold into "+N" (TW-11), one reason is
        said alone (TW-02). A water reason's line is its parts (REVIEW-FINAL F6): the parameter's name, the value, the
        bound and the point, so the browser test holds the value and the bound whole where the name gives way. Turkish
        says "alarm", never the warning's word, for alerts that may be critical (REVIEW-FINAL F3). On a wall of Small
        cards and the desk's, in the three languages."""
        self.assertEqual(_more_alerts(9, 'tr'), '9 alarm daha')
        units = reverse('farm:production_units')
        for name in ('wall', 'small'):
            for language in ('en', 'nb', 'tr'):
                for look in (ui.NEXT, ''):
                    fragment = self.fragment(SCREENS[name], look=look, language=language)
                    articles = {self.norm(key[len('card:'):]): article for key, article in _articles(fragment).items()}
                    for code, count in (('TW-14', 4), ('TW-15', 9), ('TW-16', 5), ('TW-11', None), ('TW-02', 0)):
                        reasons = re.search(r'<ul class="monitor-reasons [^"]*"[^>]*>(.*?)</ul>', articles[code], re.S).group(1)
                        items = re.findall(r'<li class="([^"]*)"[^>]*>(.*?)</li>', reasons, re.S)
                        with self.subTest(screen=name, language=language, look=look or 'classic', card=code):
                            if count == 0:                               # one reason: nothing folded
                                self.assertEqual(len(items), 1)
                                continue
                            self.assertEqual(len(items), 2)
                            (first, words), (last, rest) = items
                            if count is None:                            # notes: "+N"
                                self.assertNotIn('is-alert', last)
                                self.assertRegex(rest, r'<span aria-hidden="true">\+\d+</span>')
                                continue
                            self.assertIn('tw:text-crit-text', first)    # the worst first, a critical
                            self.assertIn('class="monitor-name', words)
                            self.assertIn('class="monitor-figure', words)
                            self.assertTrue(last.startswith('monitor-reasons-more is-alert '), last)
                            self.assertIn('tw:text-crit-text', last.split())
                            link = MORE.search(rest)
                            self.assertEqual((link.group(1), link.group(2)),
                                             (f'{units}?unit={self.units[code].pk}', _more_alerts(count, language)))

    def test_a_reasons_short_form_is_never_said_twice_on_a_card(self):
        """A reason's short form (the value against the bound it is past) is said once on a card: a % of saturation judged
        through its mg/L row is the same crossing, so that reason is said whole (monitoring/read.py _alerts; review 2,
        N10: TT-01 said "O2 (mg/L) 5.00 · critical limit 6.00" twice). Every card of the Small, Big and wall screens."""
        from monitoring.tests.golden import Tree
        for name in ('small', 'big', 'wall-big'):
            for node in Tree(self.fragment(SCREENS[name])).root.walk():
                if node.tag != 'ul' or 'monitor-reasons' not in node.classes:
                    continue
                shown = [' '.join(' '.join(text for text in _visible(item)).split()) for item in node.children
                         if not isinstance(item, str) and item.tag == 'li']
                with self.subTest(screen=name, reasons=shown):
                    self.assertEqual(len(shown), len(set(shown)))

    def test_the_other_points_say_each_values_age_in_the_new_look(self):
        """The box of a Big card's other sampling points says each point's age beside its name in the new look (the
        oldest of its values: render.other_points), an old one with the clock (and "old" for a screen reader), the
        point's name whole in its title; the classic box keeps the age in each value's title (OTHER_POINTS: TW-01's
        inlet fresh, TW-08's bottom drain 30 hours old)."""
        for look in (ui.NEXT, ''):
            articles = {self.norm(key[len('card:'):]): article
                        for key, article in _articles(self.fragment(SCREENS['big'], look=look)).items()}
            for code, old in (('TW-01', False), ('TW-08', True)):
                box = re.search(r'<div class="w w-points [^"]*">(.*?)</section>', articles[code], re.S).group(1)
                with self.subTest(look=look or 'classic', card=code):
                    # one age, the point's (its values' oldest), for the one point with values
                    self.assertEqual(box.count('class="monitor-point-age'), 1 if look else 0)
                    self.assertEqual('monitor-shape-blind' in box, bool(look) and old)
                    self.assertEqual(box.count('class="monitor-point-name" title="'), 3 if look else 0)

    def test_a_screens_change_token_is_its_looks_own(self):
        """The cards of a screen are other markup in each look, so the token a poll of one look carries never answers
        "nothing changed" (204) to the other: a person who switches the look gets the cards drawn in it at once."""
        from urllib.parse import parse_qs, urlsplit
        for name in ('simple', 'small'):
            query = self.screens[name]
            for look, other in ((ui.NEXT, ''), ('', ui.NEXT)):
                after = parse_qs(urlsplit(self.ask(CARDS, query, look=look)['X-Poll-Next']).query)['after'][0]
                with self.subTest(screen=name, look=look):
                    self.assertEqual(self.ask(CARDS, {**query, 'after': after}, look=look).status_code, 204)
                    self.assertEqual(self.ask(CARDS, {**query, 'after': after}, look=other).status_code, 200)

    def test_every_widget_has_a_new_look(self):
        """Every widget a card that flows can hold (one that may be placed: the trend is catalogued, not yet drawn) is
        drawn in the new look: by its own markup where the design draws it otherwise (render.NEXT_LOOK), else its
        classic one; the Deffeyes chart's button in the card's foot."""
        from django.template.loader import get_template
        from monitoring.cards import catalogue
        from monitoring.cards.render import FOOT, NEXT_LOOK, WidgetView
        for spec in (spec for spec in catalogue.WIDGETS.values() if spec.enabled and not spec.waits):
            view = WidgetView('w1', spec.type, 0, 0, 1, 1, spec.renderer, {}, {}, '', False, 'w-1-w1')
            get_template(view.next_renderer)
            self.assertEqual(view.next_renderer != spec.renderer, spec.type in NEXT_LOOK, spec.type)
            self.assertEqual(view.in_foot, spec.type in FOOT, spec.type)
        self.assertEqual(FOOT, {'deffeyes'})

    def test_the_classic_page_loads_none_of_the_new_looks_sheets(self):
        for look, expected in (('', False), (ui.NEXT, True)):
            html = self.ask(PAGE, SCREENS['small'], look=look).content.decode()
            for sheet in ('css/glyphs.css', 'css/monitor-next.css'):
                self.assertEqual(sheet in html, expected, f'{look or "classic"} {sheet}')

    def keep(self, name, response):
        """Writes an answer for the browser test: its body, and its next address (this module written down as one that
        keeps pages: config.test_shards.record_producer)."""
        test_shards.record_producer()
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f'{name}.html').write_text(response.content.decode(), encoding='utf-8', newline='\n')
        return {'status': response.status_code, 'next': response.get('X-Poll-Next', '')}

    def test_the_pages_are_kept_for_the_browser_test(self):
        index = {}
        for language in ('en', 'nb', 'tr'):
            for name, query in self.screens.items():
                page = self.ask(PAGE, query, language=language)
                html = page.content.decode()
                self.assertIn('data-poll-state="loading"', html)                  # the shell: no card yet
                self.assertNotIn('data-key="card:', html)
                key = f'{name}-{language}'
                index[key] = {'page': self.keep(f'page-{key}', page), 'lang': language,
                              'cards': self.keep(f'cards-{key}', self.ask(CARDS, query, language=language)),
                              'nonce': re.search(r'nonce="([^"]+)"', html).group(1)}
            for code in ('TW-02', *PANES):
                # (the pane of TW-02 is "pane-<language>", the others "pane-tw08-<language>" …)
                name = 'pane' if code == 'TW-02' else f'pane-{code.replace("-", "").lower()}'
                focus = {**SCREENS['small'], 'focus': str(self.units[code].pk)}
                page = self.ask(PAGE, focus, language=language)
                index[f'{name}-{language}'] = {
                    'page': self.keep(f'page-{name}-{language}', page), 'lang': language,
                    'cards': self.keep(f'cards-{name}-{language}', self.ask(CARDS, focus, language=language)),
                    'pane': self.keep(f'pane-{name}-{language}', self.ask(PANE, focus, language=language)),
                    'nonce': re.search(r'nonce="([^"]+)"', page.content.decode()).group(1)}
            index[f'strip-{language}'] = self.keep(f'strip-{language}',
                                                   self.ask(reverse('core:ui_strip'), language=language))
            # the walls of Small and of Big cards in the classic look (the default): no card on them hides that alerts
            # exist, and a Big card's reasons wrap and fold there too (REVIEW-FINAL F10)
            # (and the desk's other screens in the classic look too: the classic card is the golden one, and these let a
            # run compare it with an earlier run's, and the browser draw it beside the new look's)
            for wall, screen in (('wall-classic', 'wall'), ('wall-big-classic', 'wall-big'), ('small-classic', 'small'),
                                 ('simple-classic', 'simple'), ('detailed-classic', 'detailed'), ('big-classic', 'big')):
                classic = self.ask(PAGE, SCREENS[screen], look='', language=language)
                index[f'{wall}-{language}'] = {
                    'page': self.keep(f'page-{wall}-{language}', classic), 'lang': language,
                    'cards': self.keep(f'cards-{wall}-{language}', self.ask(CARDS, SCREENS[screen], look='', language=language)),
                    'nonce': re.search(r'nonce="([^"]+)"', classic.content.decode()).group(1)}
        # Production units, the page the card's "N more alerts" opens: its list, and the drawer of TW-16 (a value decided at
        # a point with a long name) and of TW-12 (its folded oxygen), in both looks (REVIEW-FINAL-4 F4-1, F4-2, F4-8)
        for look, suffix in ((ui.NEXT, ''), ('', '-classic')):
            for name, query in (('units', {}), ('units-tw16', {'unit': str(self.units['TW-16'].pk)}),
                                ('units-tw12', {'unit': str(self.units['TW-12'].pk)})):
                page = self.ask(reverse('farm:production_units'), query, look=look)
                index[f'{name}{suffix}-en'] = {'page': self.keep(f'page-{name}{suffix}-en', page), 'lang': 'en',
                                               'nonce': re.search(r'nonce="([^"]+)"', page.content.decode()).group(1)}
        # the wall of a board that is read from 2 m on a 55" TV: the grid is told its screen and distance
        from monitoring.models import MonitorBoard
        board = MonitorBoard.objects.get(name=TEST_WALL)
        wall = {'board': str(board.pk), 'mode': 'small', 'wall': '1'}
        page = self.ask(PAGE, wall)
        self.assertIn('data-screen-inches="55.0" data-distance-m="2.0"', page.content.decode())
        index['wall-board-en'] = {'page': self.keep('page-wall-board-en', page), 'lang': 'en',
                                  'cards': self.keep('cards-wall-board-en', self.ask(CARDS, wall)),
                                  'nonce': re.search(r'nonce="([^"]+)"', page.content.decode()).group(1)}
        # the Simple screen with one card flipped to Detailed (monitor-design-2 REVIEW-1 M5: it keeps the screen's columns)
        flipped = {**SCREENS['simple'], 'flip': str(self.units['TT-01'].pk)}
        page = self.ask(PAGE, flipped)
        index['simple-flip-en'] = {'page': self.keep('page-simple-flip-en', page), 'lang': 'en',
                                   'cards': self.keep('cards-simple-flip-en', self.ask(CARDS, flipped)),
                                   'nonce': re.search(r'nonce="([^"]+)"', page.content.decode()).group(1)}
        # boards of a fixed card width, compact and comfortable, of Detailed cards, their address asking for Detailed by
        # hand (an old link): the board's width wins over the screen's mode, and the band says the screen the switch
        # says, the board's own (monitor-design-2 REVIEW-2 R2-L4, the coordinator's decision of 2026-12-07)
        from monitoring.cards import builtin
        from monitoring.models import CardWidth
        hall = Tank.objects.filter(production_department=self.units['TW-01'].production_department).order_by('code')
        # ... the compact one in Norwegian and Turkish too, and a board of Detailed cards at the AUTOMATIC width, which
        # the screen's mode sizes as Simple's (REVIEW-3 R3-L3, R3-L6)
        boards = {}
        for name, width, language, mode in (('board-compact-en', CardWidth.COMPACT, 'en', 'detailed'),
                                             ('board-comfortable-en', CardWidth.COMFORTABLE, 'en', 'detailed'),
                                             ('board-compact-nb', CardWidth.COMPACT, 'nb', 'detailed'),
                                             ('board-compact-tr', CardWidth.COMPACT, 'tr', 'detailed'),
                                             ('board-auto-detailed-en', CardWidth.AUTO, 'en', '')):
            key = (width, mode)
            if key not in boards:
                boards[key] = MonitorBoard.objects.create(name=f'Test {name}', default_template_id=builtin.DETAILED,
                                                          card_width=width)
                for unit in hall:
                    boards[key].rows.create(unit=unit)
            query = {'board': str(boards[key].pk), 'occupancy': 'all', **({'mode': mode} if mode else {})}
            page, cards = self.ask(PAGE, query, language=language), self.ask(CARDS, query, language=language)
            self.assertIn(f'data-card-width="{width}"', page.content.decode())
            self.assertIn('data-key="band" data-mode="simple"', cards.content.decode())
            self.assertIn(' in-design-order"', cards.content.decode())             # (Detailed, the board's own)
            index[name] = {'page': self.keep(f'page-{name}', page), 'lang': language,
                           'cards': self.keep(f'cards-{name}', cards),
                           'nonce': re.search(r'nonce="([^"]+)"', page.content.decode()).group(1)}
        # the design's Big card in the states the world's Big screen has not (REVIEW-1 M5): a withdrawal in force on TW-02
        # with the Deffeyes chart's source that could not be read, and the screen of a person who may read the stock but
        # not the water
        from datetime import timedelta
        from unittest import mock

        from farm.handling.withdrawal import WithdrawalBlock
        from farm.stock.dates import local_today
        from monitoring import read
        from monitoring.cards import builtin
        unit = self.units['TW-02']
        fish = read.cards([unit], self.admin, read.resolve.Choice(view=builtin.BIG), read.ALL)[0].stock.shares[0].batch
        block = WithdrawalBlock(batch=fish, until=local_today(unit) + timedelta(days=5), approximate=False,
                                reason='Treated.', source=None)
        with mock.patch('farm.handling.withdrawal._providers', [lambda units, day: {unit.pk: [block]}]), \
                mock.patch.dict(read.FAILED_AT, clear=True), \
                mock.patch.object(read.water_calculation, 'charts_of', side_effect=RuntimeError('core')), \
                self.assertLogs('monitoring.read', 'ERROR'):
            page = self.ask(PAGE, SCREENS['big'])
            cards = self.ask(CARDS, SCREENS['big'])
        self.assertIn('Could not be read: Deffeyes chart', cards.content.decode())
        index['big-states-en'] = {'page': self.keep('page-big-states-en', page), 'lang': 'en',
                                  'cards': self.keep('cards-big-states-en', cards),
                                  'nonce': re.search(r'nonce="([^"]+)"', page.content.decode()).group(1)}
        self.reader('view_stockoperation')
        page = self.ask(PAGE, SCREENS['big'])
        cards = self.ask(CARDS, SCREENS['big'])
        self.assertIn('Water: not shown to you', cards.content.decode())
        index['big-reader-en'] = {'page': self.keep('page-big-reader-en', page), 'lang': 'en',
                                  'cards': self.keep('cards-big-reader-en', cards),
                                  'nonce': re.search(r'nonce="([^"]+)"', page.content.decode()).group(1)}
        self.client.force_login(self.admin)
        # the same screen after TW-01 got worse: its oxygen now past the critical limit (the announcer's case)
        water.record(self.admin, point=point_of(self.units['TW-01']), measured_at=MOMENT, source='manual',
                     values={'oxygen_mg_l': Decimal('4.5')})
        for language in ('en', 'nb', 'tr'):
            worse = self.ask(CARDS, SCREENS['small'], language=language)
            self.assertEqual(cards_say(worse.content.decode(), self.norm)['TW-01']['state'],
                             {'en': 'Critical', 'nb': 'Kritisk', 'tr': 'Kritik'}[language])
            index[f'small-{language}']['worse'] = self.keep(f'cards-small-{language}-worse', worse)
        (OUT / 'index.json').write_text(json.dumps(index, indent=1), encoding='utf-8')


class FlowMovesTests(SimpleTestCase):
    """render.flow_moves: the design's order on a built-in template only, a part moved only where it and the part it
    moves under are each on the card exactly once and readable (REVIEW-1 M6, M7)."""

    def card(self, types, template=None, hidden=()):
        from types import SimpleNamespace
        from monitoring.cards import builtin, resolve
        from monitoring.cards.render import WidgetView
        views = [WidgetView(f'w{index}', kind, 0, index, 12, 1, '', {}, {}, kind if kind in hidden else '', False,
                            f'w-1-w{index}') for index, kind in enumerate(types)]
        chosen = resolve.Resolved(SimpleNamespace(pk=builtin.DETAILED if template is None else template), {}, 'test')
        return SimpleNamespace(template=chosen, widgets=views)

    def test_a_built_in_moves_each_part_once(self):
        from monitoring.cards.render import flow_moves
        moves = flow_moves(self.card(['fish', 'feeding', 'water_table', 'health', 'tasks']))
        self.assertEqual({part: view.type for part, view in moves.items()}, {'fish': 'fish', 'health': 'health'})

    def test_a_repeated_widget_moves_nothing_of_its_pair(self):
        from monitoring.cards.render import flow_moves
        self.assertNotIn('fish', flow_moves(self.card(['fish', 'feeding', 'feeding', 'health', 'tasks'])))
        self.assertNotIn('fish', flow_moves(self.card(['fish', 'fish', 'feeding'])))
        self.assertNotIn('health', flow_moves(self.card(['fish', 'feeding', 'health', 'tasks', 'tasks'])))
        self.assertIn('fish', flow_moves(self.card(['fish', 'feeding', 'health', 'tasks', 'tasks'])))

    def test_a_part_the_person_may_not_read_moves_nothing(self):
        from monitoring.cards.render import flow_moves
        self.assertEqual(flow_moves(self.card(['fish', 'feeding', 'health', 'tasks'], hidden=('feeding', 'tasks'))), {})

    def test_a_farms_own_template_moves_nothing(self):
        from uuid import uuid4
        from monitoring.cards.render import flow_moves
        self.assertEqual(flow_moves(self.card(['fish', 'feeding', 'health', 'tasks'], template=uuid4())), {})
        self.assertEqual(flow_moves(self.card(['fish', 'feeding', 'health', 'tasks'], template='')), {})


class PairsUnsaidTests(SimpleTestCase):
    """The parity rule's pairs (_pairs_unsaid, REVIEW-1 M3): a classic pair is said as a pair, or as its term immediately
    followed by its own figure in one line; a figure swapped between two terms, or a term left without its figure
    while another one's figure equals it, is unsaid."""

    def unsaid(self, pairs, html):
        from .golden import card_says
        article = next(node for node in Tree(html).root.walk() if node.tag == 'article')

        def norm(text):
            return ' '.join(text.split())

        return _pairs_unsaid({'pairs': [list(pair) for pair in pairs]}, card_says(article, norm), article, norm)[0]

    def test_each_figure_after_its_own_term(self):
        line = ('<article><p><span>Ration</span> <b>0.6 kg</b> · <span>Fed today</span> <b>0.15 kg</b> · '
                '<span>Remaining</span> <b>0.45 kg</b></p></article>')
        self.assertEqual(self.unsaid([('Ration', '0.6 kg'), ('Fed today', '0.15 kg'), ('Remaining', '0.45 kg')], line), [])

    def test_a_swapped_figure_is_unsaid(self):
        line = '<article><p><span>Ration</span> <b>0.45 kg</b> · <span>Remaining</span> <b>0.6 kg</b></p></article>'
        self.assertEqual(self.unsaid([('Ration', '0.6 kg'), ('Remaining', '0.45 kg')], line),
                         [['Ration', '0.6 kg'], ['Remaining', '0.45 kg']])

    def test_a_lost_figure_equal_to_another_is_unsaid(self):
        # (the ration said twice, in the line and in the list: the line's spare "0.6 kg" is the ration's, never the
        # remaining one's)
        line = ('<article><p><span>Ration</span> <b>0.6 kg</b> · <span>Remaining</span> <b>–</b></p>'
                '<dl><div><dt>Ration</dt><dd>0.6 kg</dd></div></dl></article>')
        self.assertEqual(self.unsaid([('Ration', '0.6 kg'), ('Remaining', '0.6 kg')], line), [['Remaining', '0.6 kg']])

    def test_a_term_and_its_figure_in_two_lines_is_unsaid(self):
        lines = '<article><p><span>Ration</span></p><p><b>0.6 kg</b></p></article>'
        self.assertEqual(self.unsaid([('Ration', '0.6 kg')], lines), [['Ration', '0.6 kg']])
