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
from html.parser import HTMLParser

SILENT = {'script', 'style', 'template'}
FRAME = 'page-old'                        # the frame's own lines about the page (templates/app_base.html: signed out, of
                                          # another day), hidden and the same in both looks: no page's content
VALUE_CELLS = {'td', 'dd', 'output'}      # cells that hold a value: one holding only "—" says "no value"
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
        missing.append((kind, value))
    return missing
