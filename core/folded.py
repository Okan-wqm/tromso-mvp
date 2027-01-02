"""What a list folds on a phone (under 640 px), in both looks: its filters behind one button, and a long introduction after its
second line. From 640 px, and on paper, nothing is folded and neither button is there (static/css/ds.css, "On a phone").
On paper the filters are words too, all of them (`covered`): a control says nothing there, and a list must say what it covers.

Each button is a `<details>` that holds nothing: it stands before the filters (after the introduction) and the style sheet
hides what follows it (cuts what it follows) while it is closed. So it is a disclosure to the keyboard and to a screen reader,
it needs no script, the page never jumps when a script arrives, and no box of the wide page is another box than before.

The filters stand open when the address sets one, so a filtered list never looks like the whole list. The button's name says how
many are in force, and while it is closed they stand beside it in words, one the page sets by itself (a period) among them.

One rule for both looks: `filters` takes the filters as core.listprops names them (`choice`, `day`, `check`). An island's come
from there; a form the server draws is read back from its own markup by `{% folded_filters %}` (core/templatetags/folded.py)."""
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlsplit

from django.utils.translation import gettext as _

# An introduction longer than this is cut on a phone: some six lines there, more than the two that stay and the button.
LONG = 240


def in_force(filters, whole=False):
    """[(name, words)] of the filters that change what the list shows: a box that is ticked, a day that is given, a choice that is not the
    first one ("All sites"); with `whole` the first ones too, for the first of a list may be "Open" and not "All"."""
    said = []
    for each in filters:
        value, label = each['value'], str(each['label'])
        if each['kind'] == 'select':
            options = [*each['options'], *(option for group in each['groups'] for option in group['options'])]
            chosen = next((option for option in options if option['value'] == value), None)
            if chosen is not None and (whole or chosen is not options[0]):
                said.append((each['name'], f'{label}: {chosen["label"]}'))
        elif value:
            said.append((each['name'], label if each['kind'] == 'check' else f'{label}: {value}'))
    return said


def _words(said):
    return ' · '.join(words for _name, words in said)


def filters(each, address):
    """The button of the filters `each`: its name with their number, whether they stand open (`address`, the request's GET, sets
    one that is in force), those in force in words, and what the list covers in words for paper. None for a list without filters."""
    if not each:
        return None
    said = in_force(each)
    return {'label': _named(len(said)),
            'open': any(address.get(name) for name, _words in said), 'said': _words(said),
            'covered': _words(in_force(each, whole=True))}


def _named(count):
    return _('Filters (%(count)s)') % {'count': count} if count else _('Filters')


def often(each):
    """The filters `each` with `often` said of every one: whether it stands in the toolbar's one line beside the search, or behind
    "Filters". A list names its two or three (core.listprops `choice`, `often`); one that names none has all of them there when they are
    two at most, else its first two choices, which a list gives in the order of their use."""
    if not any(one.get('often') for one in each):
        first = each if len(each) <= 2 else [one for one in each if one['kind'] == 'select' and one.get('often') is not False][:2]
        each = [{**one, 'often': one in first and one.get('often') is not False} for one in each]
    return [{**one, 'often': bool(one.get('often'))} for one in each]


def toolbar(each, address, search=None):
    """What a toolbar says of its filters `each` (`often`) and its `search` ({name, value, label}): the name of the button the filters
    stand behind on a phone (`label`, with the number in force), and of the one the less used stand behind on a desk (`rest`, None without
    any); what is in force as `chips`, each with the address that takes it off (None for what the page sets by itself: a period), and
    the address without any of it (`clear`); and what the list covers, for paper. None for a list with nothing to filter."""
    if not each and not search:
        return None

    def without(*names):
        left = address.copy()
        for name in (*names, 'page', 'ui'):
            left.pop(name, None)
        return f'?{left.urlencode()}'
    said, rest = in_force(each), [one for one in each if not one['often']]
    chips = [{'label': words, 'href': without(name) if address.get(name) else None} for name, words in said]
    if search and search['value']:
        chips.insert(0, {'label': f"{_('Search')}: {search['value']}", 'href': without(search['name'])})
    taken = [name for name, _words in said] + ([search['name']] if search else [])
    return {'label': _named(len(said)) if each else None, 'rest': _named(len(in_force(rest))) if rest else None, 'chips': chips,
            'clear': {'href': without(*taken), 'label': _('Clear')} if any(chip['href'] for chip in chips) else None,
            'takeOff': _('Take off'), 'covered': _words(in_force(each, whole=True))}


def intro(text):
    """The words of the button that shows the whole of a long introduction, None for one that is not cut."""
    return {'more': _('Read it all'), 'less': _('Show less')} if len(text) > LONG else None


class _Controls(HTMLParser):
    """The filters of a form, from its own markup, as core.listprops would say them: a select, a day or a text, a check box, and a
    row of links of which one is pressed (Production units): the filter is what their addresses differ in. A search is no filter."""

    NOT_FILTERS = {'hidden', 'search', 'submit', 'button', 'reset'}

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.found, self.named, self.ids, self.search = [], {}, {}, None
        self.label = self.select = self.links = self.option = None
        self.feed(html)
        self.close()
        for name, each in self.ids.items():
            each['label'] = each['label'] or self.named.get(name, '')
        for each in self.found:
            each['label'] = ' '.join(each['label'].split())
            for option in each['options']:
                option['label'] = ' '.join(option['label'].split())
            if each['name'] is None:
                asked = [option['value'] for option in each['options']]
                each['name'] = next((name for name in dict.fromkeys(name for query in asked for name in query)
                                     if len({query.get(name) for query in asked}) > 1), '')
                for option, query in zip(each['options'], asked, strict=True):
                    option['value'] = query.get(each['name'], '')
                each['value'] = (each['value'] or {}).get(each['name'], '')
            if each['kind'] == 'select' and each['value'] is None:
                each['value'] = each['options'][0]['value'] if each['options'] else ''

    def add(self, kind, said, value):
        each = {'kind': kind, 'name': said.get('name') or '', 'label': said.get('aria-label') or '', 'value': value,
                'options': [], 'groups': []}
        self.found.append(each)
        if not each['label'] and self.label is not None:
            self.label['of'] = each
        elif said.get('id'):
            self.ids[said['id']] = each
        return each

    def handle_starttag(self, tag, attrs):
        said = dict(attrs)
        if tag == 'label':
            self.label = {'for': said.get('for'), 'text': '', 'of': None}
        elif tag == 'select':
            self.select = self.add('select', said, None)
        elif tag == 'option' and self.select is not None:
            self.option = {'value': said.get('value'), 'label': ''}
            self.select['options'].append(self.option)
            if 'selected' in said:
                self.select['value'] = said.get('value')
        elif tag == 'input' and said.get('type') == 'search':
            self.search = {'name': said.get('name') or '', 'value': said.get('value') or ''}
        elif tag == 'input' and said.get('type', 'text') not in self.NOT_FILTERS:
            if said.get('type') == 'checkbox':
                self.add('check', said, '1' if 'checked' in said else '')
            else:
                self.add('day', said, said.get('value') or '')
        elif said.get('role') == 'group':
            self.links = self.add('select', said, None)
            self.links['name'] = None       # named once its links are read
        elif tag == 'a' and self.links is not None:
            self.option = {'value': dict(parse_qsl(urlsplit(said.get('href') or '').query)), 'label': ''}
            self.links['options'].append(self.option)
            if said.get('aria-pressed') == 'true':
                self.links['value'] = self.option['value']

    def handle_endtag(self, tag):
        if tag == 'label' and self.label is not None:
            if self.label['of'] is not None:
                self.label['of']['label'] = self.label['text']
            elif self.label['for']:
                self.named[self.label['for']] = self.label['text']
            self.label = None
        elif tag in ('option', 'a'):
            self.option = None
        elif tag == 'select':
            self.select = None
        elif tag == 'div':
            self.links = None

    def handle_data(self, data):
        if self.option is not None:
            self.option['label'] += data
        elif self.label is not None and self.select is None:
            self.label['text'] += data


def read(html):
    """The filters of a form the server drew."""
    return _Controls(html).found


def read_search(html):
    """The search of a form the server drew: {name, value}, None without one."""
    return _Controls(html).search
