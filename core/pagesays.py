"""What a page says, whatever its markup: the characterisation a new page (`?ui=next`) is held to against the old one.

A page's content is its <main>. What it says is every run of text in it (outside <script>, <style> and <template>), every
link's address and every form control's name: one item each, whitespace squashed. A new page draws its body from a JSON
payload in the browser, so the new page's server answer is checked through that payload: every item the old page says
must be a string of the payload, as many times as the old page says it, or (text longer than three characters, never a
bare figure) inside one (`unsaid`). Text the old page draws from several values in one element
("920 kg" then "1 lot") is two runs, so each is looked for on its own. An address must be carried exactly.

The comparison runs in one test on one fixture, the old page and the new one side by side, so nothing is recorded and
nothing ages: a page that drops a fact (a column, a warning, a count, a link) fails, a page that adds one does not."""
import html
import json
import re
from collections import Counter
from functools import lru_cache
from html.parser import HTMLParser

SILENT = {'script', 'style', 'template'}
FRAME = 'page-old'                        # the frame's own lines about the page (templates/app_base.html: signed out, of
                                          # another day), hidden and the same in both looks: no page's content
VALUE_CELLS = {'td', 'dd', 'output'}      # cells that hold a value: one holding only "—" says "no value"
# What the new look's pages say in other words since they begin with their work: a classic page's paragraph, known by how its
# English text begins (found in the catalogue, so it holds in every language), and the names of the explanations (or the whole
# text of the notice or line, or how it begins) that say it now. The paragraph counts as said only while the page carries every one of them.
# It goes with the classic look.
ANEW = {
    'A recurring task plans its tasks up to': ('How far ahead', 'When it is changed or paused'),
    'What the stock book took out for these fish: their': ('What the stock book took out for these fish, at their',),
    'What is on hand at the site divided by the kilos fed a day there': ('On hand at the site, divided by the kilos fed there a day.',),
    'Fasts too short and medicine withdrawals. What else': ('Fasts too short and medicine withdrawals stand here. What else',),
    'A trial of one species on one site: its groups, their replicates and': ('What an experiment is', 'From draft to start'),
    'What only the authority can answer, and on which': ('Why these questions', 'What to do'),
    'State the water flow of these systems': ('It decides whether a salinity measured in the system counts',),
    'A sample says where it was taken': ('What a point is for', 'Flow and share of the outflow'),
    'These fish are kept today, and no limit judges': ('These fish are kept today. Their monitoring cards say',),
    'The water each species is kept in. A value outside': ('How a value is judged', 'Which row holds', 'The values'),
    'The withdrawal is the product’s, as its SPC': (
        'Withdrawal', 'How a treatment counts it', 'A species with no withdrawal recorded'),
    'How long fish must have been without feed before': (
        'Fasting before it', 'Purging', 'Which rule holds', 'Too short a fast', 'The values'),
    'A value is fresh while both its own time': (
        'When a value is fresh', 'What an old value is used for', 'A value that waited on its way without a time of its own'),
    'A message the ingest could not store is kept': (
        'What is kept here', 'A message refused as too old', 'A value that waited on its way without a time of its own',
        'How long and how many'),
    'Each time a rule holds it is an alarm of': ('Each time a rule holds, it is an alarm.',),
    'A message kept from a broker session the broker': ('What was lost', 'What to do'),
    'Each value is judged on read against': ('How a value is judged', 'A unit without fish', 'Where a value was taken'),
    'Recorded as dead in this unit today and over the last 7 days, or since': (
        'Recorded as dead in this unit today and over the last 7 days, and their share',),
    'Of the fish that came into this unit, since they came: dead fish only.': ('“Survival here” is of the fish that came',),
    'Biological feed conversion ratio: the feed given per kg': ('bFCR is the biological feed conversion ratio',),
    'Estimated: the measured weight and the feed since': ('The average weight is an estimate',),
    'Specific feeding rate: the share of the body weight': ('The estimated biomass times the feeding rate (SFR)',),
    'One channel of a water quantity the limits judge has': ('They measure water the limits judge, but no active rule “No fresh value” watches',),
    'A snoozed alarm is still raised, kept and cleared': ('What a snooze does', 'Where to snooze'),
    'Every table the application stores': ('What stands here', 'Deleted records'),
    'Fish already on the farm when it started using the platform': ('What stands here', 'Who registers one'),
    # the way to a page's file stands under its table
    'Every warning chosen is in the file.': ('Every warning chosen is in the file:',),
    'Every line of these records is in the file.': ('Every line of these records is in the file:',),
    # the points of one unit: the tabs lead back to all of them, and its Add is the unit's own
    'The points of %(owner)s.': ('All points',), 'Show all': ('All points',), 'Add a point to it': ('All points',),
    'Alarm flood: %(size)s open %(severity)s alarms of one kind since %(since)s, the first:': (
        'Alarm flood: %(size)s open %(severity)s alarms of one kind since %(since)s.', 'Each is listed below; a person gets one message for them.'),
    'The deployment\'s settings (the environment of': ('These are set where the program is installed, not here.',),
    # the heads and buttons of what folded the classic paragraphs
    'How values are judged': ('How a value is judged',), 'Fish with no limit': ('These fish are kept today. Their',),
    'Read it all': (), 'Show less': (),
}
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}


def squash(text):
    return ' '.join(str(text).replace('\xa0', ' ').split())


class _Main(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth, self.silent, self.stack, self.items = 0, 0, [], []
        self.frame = None           # how deep the frame's own lines stand, while they are read
        self.cells = []             # the words of the value cells open now (td, dd, output): [[text, …], …]

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'main':
            self.depth += 1
        if not self.depth:
            return
        if tag in SILENT:
            self.silent += 1
        if attrs.get('id') == FRAME:
            self.silent += 1
            self.frame = len(self.stack)
        if not self.silent:
            if tag == 'a' and attrs.get('href'):
                self.items.append(('href', attrs['href']))
            if tag in ('input', 'select', 'textarea', 'button') and attrs.get('name') \
                    and attrs.get('type') != 'hidden':
                self.items.append(('control', attrs['name']))
            for name in ('aria-label', 'title', 'placeholder'):
                if attrs.get(name):
                    self.items.append(('text', squash(attrs[name])))
        if tag in VALUE_CELLS:
            self.cells.append([])
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag in SILENT and self.silent:
            self.silent -= 1
        if tag == 'main':
            self.depth -= 1
        if tag in VALUE_CELLS and self.cells:
            words = squash(''.join(self.cells.pop()))
            # A value cell that says only a mark ("—": no value, "–") says a fact: the mark is the value. Between words
            # the same mark is a separator (handle_data).
            if words and not any(char.isalnum() for char in words) and not self.silent:
                self.items.append(('text', words))
        while self.stack and self.stack.pop() != tag:
            pass
        if self.frame is not None and len(self.stack) <= self.frame:
            self.silent -= 1
            self.frame = None

    def handle_data(self, data):
        # A run of only punctuation or symbols ("·" between two facts, "→" from an old value to a new one) is a separator,
        # layout and not a fact: the new page draws its own; a run with a letter or a digit is said. A value cell holding
        # nothing but such a mark is the exception (handle_endtag).
        for cell in self.cells:
            cell.append(data)
        if self.depth and not self.silent and any(char.isalnum() for char in data):
            self.items.append(('text', squash(data)))


def says(html):
    """[(kind, value)] of a page's <main>, in reading order: 'text' runs, 'href' addresses, 'control' names."""
    parser = _Main()
    parser.feed(html if isinstance(html, str) else html.decode())
    parser.close()
    return parser.items


def strings(payload, keys=True):
    """Every string of a JSON payload (its keys too, unless `keys` is False), squashed."""
    found = []

    def walk(value):
        if isinstance(value, str):
            found.append(squash(value))
        elif isinstance(value, dict):
            for key, item in value.items():
                if keys:
                    found.append(squash(key))
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)
        elif value is not None and not isinstance(value, bool):
            found.append(str(value))
    walk(json.loads(payload) if isinstance(payload, (str, bytes)) else payload)
    return found


def units_apart(payload):
    """What a page that says a figure's unit beside its box says in two runs ("Depth", "(m)": registration/_field.html), of every
    field of the payload whose label has both in one."""
    found = []

    def walk(value):
        if isinstance(value, dict):
            unit, label = value.get('unit'), value.get('label')
            if unit and isinstance(label, str) and label.endswith(f'({unit})'):
                found.extend((squash(label.removesuffix(f'({unit})')), f'({squash(unit)})'))
        for each in value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple)) else ():
            walk(each)
    walk(json.loads(payload) if isinstance(payload, (str, bytes)) else payload)
    return found


def clock_held():
    """Whether `timezone.now()` stands still here: it is replaced by a stand-in that gives one moment
    (core.testing.one_moment, a FrozenClock class that does not run on, a test's own patch with a return value), never
    a clock that runs (the run's TEST_CLOCK, a StartedClock). `unsaid` asks it, and so does
    monitoring.tests.golden.says_missing (through core.testing, which hands it on as `held`): two renders on either side
    of a minute's edge say two different times (CI runs 46062378753 and 46117946195), so no comparison of two looks
    runs on a moving clock."""
    from unittest import mock

    from django.utils import timezone
    return isinstance(timezone.now, mock.NonCallableMock) and timezone.now.side_effect is None


def _as_said(message):
    """A message of the catalogue as the patterns of its runs on a page: a link or a tag ends a run, a %(value)s is any value."""
    return [re.sub(r'%\\\(\w+\\\)[sd]|%[sd]', '.+?', re.escape(squash(run))) for run in re.split(r'<[^>]+>', message) if squash(run)]


@lru_cache
def _anew():
    """[(pattern of a run of the classic paragraph, patterns that say it now)], in every language of the program."""
    from django.conf import settings
    from django.utils.translation import trans_real
    def begun(english, begins):                 # a name is meant whole, a text by how it begins
        return english == begins or len(begins) > 24 and english.startswith(begins)

    found = []
    for code, _name in settings.LANGUAGES:
        # every message of the program by its English text: English itself is in no catalogue, and a text so new that the
        # catalogues do not have it yet is shown in English
        texts = {}
        for key, said in trans_real.translation('tr' if code == 'en' else code)._catalog.items():
            english = key[0] if isinstance(key, tuple) else key
            texts.setdefault(english.rpartition('\x04')[2], []).append(english.rpartition('\x04')[2] if code == 'en' else said)
        for old, new in ANEW.items():
            now = [[run for each in [*(text for english, said in texts.items() if begun(english, begins) for text in said), begins]
                    for run in _as_said(each)[:1]] for begins in new]
            found += [(run, now) for text in [*(text for english, said in texts.items() if begun(english, old) for text in said), old]
                      for run in _as_said(text)
                      if len(run) > 6]                  # (a link's own word in the paragraph is a run like any other)
    return found


def _said_anew(value, carried):
    """Whether the new page says this run of the classic page in the words of ANEW: each of them, in one language."""
    return any(re.fullmatch(f'{run}.*', value) and all(any(re.search(each, text) for each in begins for text in carried) for begins in now)
               for run, now in _anew())


def _said_in_sentences(value, carried):
    """Whether the new page says each sentence of this run of the classic page, in whatever places: a notice's first sentence over
    the work, the rest behind it. A sentence of one or two words says nothing by itself and is not taken for one."""
    parts = re.split(r'(?<=[.!?])\s+(?=[^\W_])', value)
    return len(parts) > 1 and all(len(part.split()) > 2 and any(part in each for each in carried) for part in parts)


# whether the alarms are checked and sent: the new look says it once, in the line at the top of every page (core/ui.py `watch_item`),
# and the whole of it on the page that line leads to
ALARM_STATE = re.compile(r'<(p|span)\b[^>]*\sdata-alarm-state[^>]*>.*?</\1>', re.S)
SAID_AT_THE_TOP = 'data-strip="watch"'
# the way back to the list a record is in: the classic page's "All ...", under its parts; in the new look the trail at the top of
# the page (templates/core/_way.html), when it leads to the same address
WAY_BACK = re.compile(r'<a class="ui-way-here" href="([^"]+)">')
ALL_OF_THEM = r'<a class="button button-ghost" href="{}" data-modal-close>.*?</a>'
# a list's filters: the classic page has a button "Filter" that sends them, and one line of what is in force; the new look's toolbar
# (core.listprops.bar) a button of its own (`submit`) and a chip for each, which takes it off
SENDS = re.compile(r'<button type="submit"[^>]*>([^<]*)</button>')
IN_FORCE = re.compile(r'<p class="ui-filters-said">([^<]*)</p>')
DRAWN_TOOLBAR = '<div class="ui-toolbar ui-list-bar">'
DRAWN_CHIP = re.compile(r'<li>(?:<a href="[^"]*" title="[^"]*"><span class="sr-only">[^<]*</span>([^<]*)|<span>([^<]*)</span>)')


def _toolbars(payload):
    """The toolbars of a payload (of several pages' too)."""
    if isinstance(payload, (str, bytes)):
        payload = json.loads(payload)
    if isinstance(payload, dict):
        if 'submit' in payload and 'fold' in payload:
            yield payload
        payload = list(payload.values())
    if isinstance(payload, (list, tuple)):
        for each in payload:
            if isinstance(each, (dict, list, tuple)):
                yield from _toolbars(each)


def _filters_said(old_html, payload, new_html=None):
    """The old page without its filters' button and without its line of what is in force, when a toolbar of the new one (an island's,
    or one the server draws: templates/ui/_toolbar.html) has its own button and every filter of that line as a chip; the filters
    themselves are compared as every control is."""
    from django.conf import settings
    from django.utils.translation import gettext, override
    toolbars = [each for each in _toolbars(payload) if each['submit']]
    drawn = DRAWN_TOOLBAR in (new_html or '')
    if not toolbars and not drawn:
        return old_html
    words = set()
    for code, _name in settings.LANGUAGES:
        with override(code):
            words.add(gettext('Filter'))
    chips = [chip['label'] for each in toolbars for chip in (each['fold'] or {}).get('chips') or ()]
    if drawn:
        chips += [html.unescape(one or other) for one, other in DRAWN_CHIP.findall(new_html)]
    chips.sort(key=len, reverse=True)

    def in_chips(found):
        left = html.unescape(found[1])
        for label in chips:
            left = left.replace(label, '', 1)
        return found[0] if any(char.isalnum() for char in left) else ''
    return IN_FORCE.sub(in_chips, SENDS.sub(lambda found: '' if found[1].strip() in words else found[0], old_html))


def unsaid(old_html, payload, ignore=(), new_html=None, once=(), said_as=None):
    """The items of the old page that the new page does not carry: [] when the new page can say all the old one said.
    The new page is its island's payload and, given `new_html`, what its own server-rendered <main> says around the island
    (the page head: its heading). `ignore` are texts the new page says by design in another way, each named with its
    reason by the caller's test. `once` are texts the old page repeats as layout (a form's tab label on its tab and again
    as its panel's heading) that the new page must say, once at least. A control's name is one control, however many
    boxes carry it (a group of boxes): it must be carried, not counted. `said_as` ({old text: new text}) are facts the new
    page says another way by design (a duration in minutes there, "37 h 30 min" here: core.durations): the old text is
    carried when the new one is, word for word. A list's filters are sent by the toolbar's own button and said by its chips
    (`_filters_said`). Asked with the clock held only (`clock_held`), the two pages rendered
    with it held too. The alarms' state (ALARM_STATE) is carried by the line at the top of the new page, when that line says it, and the
    way back to the list by its trail."""
    if not clock_held():
        raise AssertionError('unsaid compares two renders: render both, and compare them, with the clock held '
                             '(core.testing.one_moment(), or a FrozenClock class), or it may move between them.')
    if new_html is not None and SAID_AT_THE_TOP in new_html:
        old_html = ALARM_STATE.sub('', old_html)
    if new_html is not None and (back := WAY_BACK.search(new_html)):
        old_html = re.sub(ALL_OF_THEM.format(re.escape(back.group(1))), '', old_html, flags=re.S)
    old_html = _filters_said(old_html, payload, new_html)
    carried = strings(payload) + ([value for _kind, value in says(new_html)] if new_html is not None else [])
    left = Counter(carried + units_apart(payload))
    # a control's name is carried as a value of the payload (a widget's name) or a control of the new page's own markup,
    # never by a key of the payload's JSON ("name", "label", "kind")
    controls = set(strings(payload, keys=False)) | ({value for kind, value in says(new_html) if kind == 'control'}
                                                    if new_html is not None else set())
    missing = []
    for kind, value in says(old_html):
        if value in ignore:
            continue
        if kind == 'control':
            if value not in controls:
                missing.append((kind, value))
            continue
        if value in once and value in left:
            continue
        if said_as and value in said_as:
            if said_as[value] not in left and not any(said_as[value] in each for each in carried):
                missing.append((kind, value))
            continue
        if left[value] > 0:                     # a value of its own, as many times as the old page says it
            left[value] -= 1
            continue
        if kind == 'text' and len(value) > 3 and any(value in each for each in carried):
            continue                            # a run inside a longer sentence of the payload, never a bare figure
        if kind == 'text' and (_said_in_sentences(value, carried) or _said_anew(value, carried)):
            continue
        missing.append((kind, value))
    return missing
