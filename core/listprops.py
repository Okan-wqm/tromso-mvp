"""The props of the new look's list page (island `list-page`, frontend/islands/ui/ListPage.tsx), drawn behind `?ui=next` by
the one list view (core.crud.ListView): the toolbar (search and filters as one GET form, so the server reads the address
and stays the only source of what is listed), the link tabs of a tab's views, its notices, the table with each row's
actions, the empty state and the pager. Every word is the classic page's own msgid (crud/list.html, crud/_pager.html and
the tab's list template), so the new page says nothing the old one did not; core.pagesays holds each page to its old one.

A tab draws its list here by giving `Resource.list_rows(view, objects, context)`: the columns and the rows of its table
(built with `column`, `cell`, `chip`, `link`, `post` and `row` below) and, if it has them, its tabs, notices and lines.
Its filters are `Resource.list_filters(view, context)` (`choice`). A tab without `list_rows` keeps its classic list in the
new look as well.

Row titles and actions are the records' own addresses: in the new look they open the record form page, not a dialog."""
from pathlib import Path

from django.conf import settings
from django.middleware.csrf import get_token
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from . import folded, ui

ICONS = Path(settings.BASE_DIR) / 'templates' / 'icons'
TONES = ('critical', 'warning')       # of a notice, worst first: what explains is a `how`, what leads on a `foot`
IN_SIGHT = 2                          # how many notices stand over a page's work; every critical one does (`over`)
STATUS_CHIP = {'active': 'ok', 'inactive': 'neutral'}     # a record's Active / Inactive as its chip
# A record's status as its chip, by the classic list's badge (`badge badge-<status>`; static/css/ds.css maps each onto a
# tone): the same tone, but an active or operational record is the design's OK and a trial status its hold.
BADGE_CHIP = {
    **dict.fromkeys(('active', 'operational'), 'ok'),
    **dict.fromkeys(('harvesting', 'reviewed', 'done'), 'note'),
    **dict.fromkeys(('inactive', 'construction', 'standby', 'decommissioned', 'discontinued', 'preparing', 'fallow',
                     'draft', 'cancelled'), 'neutral'),
    **dict.fromkeys(('maintenance', 'repair', 'cleaning', 'suspended', 'retired'), 'warning'),
    **dict.fromkeys(('closed', 'offline', 'out_of_service', 'quarantine', 'blocked'), 'critical'),
    **dict.fromkeys(('experimental', 'in_progress'), 'hold'),
}
CHIPS = {'ok', 'warning', 'critical', 'hold', 'neutral', 'note', 'accent', 'stale', 'nodata'}


def _icon(name):
    """An icon of the one set (templates/icons): a name the island cannot draw is refused here, not drawn blank."""
    if not (ICONS / f'{name}.svg').is_file():
        raise ValueError(f'no icon {name!r} in templates/icons')
    return name


def column(key, label, numeric=False, phone=None, folded=False, wide=None, help=''):
    """A column: its name and whether it holds figures (right-aligned, never broken; their unit stands in the name). `phone`: whether it
    stands on a phone's card at once (True), or with the card's further values (False); None: the first ones do (`on_a_phone`). `folded`: how a figure came about, which stands in the
    row's fold-out under the column's name and not in the row, unless one of its cells says something to be seen at once (`table`).
    `wide`: room for its words ('some', 'long'); False: they may wrap in a narrow column, where the figures beside it need the room;
    None: the two columns with the longest words get it (`_wide`). `help`: what its values mean or how they are worked out, behind the
    "?" of its head and, by its name, in "How it is worked out" at the table's foot (`explained`), the one place a phone's cards and
    paper have."""
    said = {'key': key, 'label': str(label), 'numeric': bool(numeric)}
    if phone is not None:
        said['phone'] = bool(phone)
    if folded:
        said['folded'] = True
    if wide is not None:
        said['wide'] = wide
    if help:
        said['help'] = str(help)
    return said


def chip(kind, text):
    if kind not in CHIPS:
        raise ValueError(f'no chip kind {kind!r}')
    return {'kind': kind, 'text': str(text)}


# What one small line under a cell's value holds: a name and its place ("Test Hall A · Test Site North"). A line alone may be a
# little longer before it is a sentence.
LINE, ALONE = 38, 52
PROSE = 80      # prose (a cell's `cut`: a note, a question) longer than this has its start alone in the cell


def _kept(items):
    """How many of a cell's `items` stand in the one line under its value; the others go to the row's fold-out."""
    room, kept = LINE, 0
    for item in items:
        room -= len(item) + (3 if kept else 0)
        if room < 0:
            break
        kept += 1
    return kept or int(bool(items) and len(items[0]) <= ALONE)


def _start(text):
    """The start of a long text, cut at a word."""
    return f"{text[:PROSE - 10].rsplit(' ', 1)[0].rstrip(' ,;:·–')}…"


def cell(text=None, *, href=None, strong=False, sub=(), keep=None, chip=None, chips=(), gauge=None, details=None, pips=None,
         figure=False, more=None, alert=None, cut=False):
    """One cell, read in one glance: its text (a link to `href`) or its `chip`, and one line under it of the items of `sub` (empty
    ones left out): as many as the line holds, or the first `keep` of them. The items after those go to the row's own fold-out
    ("Details"), each cell's under its column's name, and so does `more` (`details` below: how a water value was worked out).
    A text stands whole, however long: the last words of a withdrawal, a limit or a warning may be the ones that count. Only prose that
    its list names as such (`cut=True`: a note, a question, what a table holds) is cut past PROSE letters, and the whole of it is the
    first thing the fold-out says (`whole`).
    What a person must not miss is never an item of `sub` that may be folded: it is the `chip`, one of `chips`, or the
    `alert`, a line of its own in its kind's tone. A `gauge` (below) is the line under the text; `details` is drawn in place of the
    text, closed; `pips` (below) before it; `figure`: the text is the row's figure, drawn large (the meal board's next meal)."""
    said = {'text': None if text is None else str(text), 'href': href or None, 'strong': bool(strong),
            'chip': chip, 'chips': list(chips), 'sub': [str(item) for item in sub if item not in (None, '')]}
    if cut and said['text'] is not None and len(said['text']) > PROSE:
        said['text'], said['whole'] = _start(said['text']), said['text']
    stands = _kept(said['sub']) if keep is None else keep
    if gauge is not None and keep is None:
        stands = 0                     # its bar and its words are the line
    if stands < len(said['sub']):
        said['keep'] = stands
    if gauge is not None:
        said['gauge'] = gauge
    if details is not None:
        said['details'] = details
    if pips is not None:
        said['pips'] = pips
    if figure:
        said['figure'] = True
    if more is not None:
        said['more'] = more
    if alert is not None:
        said['alert'] = alert          # a `chip`: a line of its own under the sub-lines, in its kind's tone (not a chip)
    return said


def named(label, *values):
    """A value that stands as a small line under the cell it belongs to, named as its column would be ("Transport: Ronja"): one
    of a cell's `sub`, '' when there is nothing to say. For a table with more columns than an office screen of 1280 px shows
    (static/css/ds.css, An office screen): what is decided on keeps its column, nothing is left out. The classic lists write
    the same line (`{% named %}`, core/templatetags/crud.py). The values stay letter for letter what they are in a cell of
    their own: a test that says a hidden figure is on no page (experiments) looks for them as written."""
    said = ', '.join(str(value) for value in values if value not in (None, ''))
    return f'{label}: {said}' if said else ''


PIP_STATES = {'done', 'next', ''}


def pips(states, label):
    """A day's meals as pips (frontend/islands/ui/Pips.tsx, the classic .ui-pips): one state per planned meal, 'done',
    'next' or '' (to come), as farm.templatetags.feeding.DayMeals.pips gives them, and `label` their words ("2 meals
    done, 4 planned": DayMeals.words): the pips are never the only cue."""
    states = [str(state) for state in states]
    if not set(states) <= PIP_STATES:
        raise ValueError(f'no pip state in {states!r}')
    return {'states': states, 'label': str(label)}


def gauge(share, text, status=None):
    """A share of a whole as a bar and in words (frontend/islands/ui/Gauge.tsx): `share` in % (None is 0; the bar is full
    from 100), `text` the share said ("12 % of capacity": the bar is never the only cue), `status` critical or warning."""
    if status not in (None, 'critical', 'warning'):
        raise ValueError(f'no gauge status {status!r}')
    value = 0.0 if share in (None, '') else max(0.0, min(float(share), 100.0))
    return {'value': round(value, 1), 'text': str(text), 'status': status}


def _action(kind, href, label, icon, danger, labelled, word, **more):
    said = {'kind': kind, 'href': href, 'label': str(label), 'icon': _icon(icon), 'danger': bool(danger), **more}
    if labelled:
        said['labelled'] = True
    if word:
        said['word'] = str(word)
    return said


def link(href, label, icon, danger=False, labelled=False, word=None):
    """A row's action that opens a page (the record's edit, its delete confirmation). `labelled`: the next thing to do with the
    row, which stands in it with its word (the meal board's Record meal): the first such one of a row does, one a row, and
    never what deletes or voids (`danger`); every other stands in the row's menu, what deletes last (frontend/islands/ui/ListPage.tsx).
    `word`: the word of its line there ("Edit"), where `label` says the record too ("Edit Tank 1") and is read out."""
    return _action('link', href, label, icon, danger, labelled, word)


def post(href, label, icon, fields=(), danger=False, labelled=False, word=None):
    """A row's action that posts at once (with the page's CSRF token): Acknowledge, Resolve, an invitation. The rest as `link`."""
    return _action('post', href, label, icon, danger, labelled, word,
                   fields=[{'name': name, 'value': str(value)} for name, value in fields])


def details(summary, lines):
    """A cell's closed disclosure: its summary, and its lines (empty ones left out) shown when it is opened."""
    return {'summary': str(summary), 'lines': [str(line) for line in lines if line not in (None, '')]}


def badge(status, text):
    """A record's status as its chip (BADGE_CHIP) in its words (`get_status_display`); a status with no tone is neutral."""
    return cell(chip=chip(BADGE_CHIP.get(status, 'neutral'), text))


def cards(chip=None, foot=()):
    """The rows drawn as a grid of cards instead of a table (ListPage.tsx `cards`; Sites, as its classic page): a card's
    head is the first column's cell with the `chip` column's beside it, its facts the other columns (label and cell, an
    empty cell left out), its foot the `foot` columns and the row's actions."""
    return {'chip': chip, 'foot': list(foot)}


def row(key, cells, actions=(), status=None, voided=False):
    return {'key': str(key), 'status': status, 'voided': bool(voided), 'cells': cells, 'actions': list(actions)}


CARD = 4        # the values a phone's card shows at once besides its name
AT_ONCE = {'critical', 'warning', 'stale', 'hold'}


def _at_once(cell):
    """Whether a cell says something a person must see without pressing anything: a critical or warning value, one that is too old, a
    withdrawal that holds."""
    marks = [cell.get('chip'), cell.get('alert'), *cell.get('chips', ())]
    return any(mark and mark['kind'] in AT_ONCE for mark in marks) or (cell.get('gauge') or {}).get('status') in AT_ONCE


def _blank(cell):
    """Whether a cell has nothing to say in the row itself, or a dash for nothing."""
    return not cell or cell.get('text') in (None, '', '–') and not cell.get('sub', [])[:cell.get('keep')] and not any(
        cell.get(part) for part in ('chip', 'chips', 'details', 'alert', 'gauge', 'pips'))


def on_a_phone(columns, rows):
    """A phone's card is read in one glance too (rule R7): its name and the first CARD values, or those the list names (`column`'s
    `phone`), and whatever is critical, a warning, too old or held, in whatever column it stands. A row's other values (`later`:
    the keys of their columns) open with the row's fold-out; one with nothing but a dash waits there too."""
    given = sum(each.get('phone') is True for each in columns[1:])
    room, later = CARD - given, set()
    for each in columns[1:]:
        if each.get('phone') is None and room > 0:
            room -= 1
        elif not each.get('phone'):
            later.add(each['key'])
    for each in rows:
        cells = each['cells']
        each['later'] = [column['key'] for column in columns[1:]
                         if _blank(cells.get(column['key'])) or column['key'] in later and not _at_once(cells[column['key']])]


WIDE, LONG = 24, 45       # a cell that says more than this in its value or its line is the better for room, or for more of it


def _wide(columns, rows):
    """{key: 'some' or 'long'} of the (two at most) columns with the longest words, which the table gives room to, so that a reason is two
    lines and not six: widths go by what the columns hold."""
    def longest(key):
        cells = [each['cells'].get(key) for each in rows]
        return max((max(len(cell['text'] or ''), len(' · '.join(cell['sub'][:cell.get('keep')])), len((cell.get('alert') or {}).get('text', '')))
                    for cell in cells if cell), default=0)
    found = sorted(((longest(each['key']), each['key']) for each in columns[1:] if not each['numeric'] and each.get('wide') is None), reverse=True)
    return {key: 'long' if said > LONG else 'some' for said, key in found[:2] if said > WIDE} | {
        each['key']: each['wide'] for each in columns if each.get('wide')}


def table(label, columns, rows, sorting=None):
    """The table of a list: its name, its columns with their sorting (core.query.Sorting), its rows, and the words of their menus
    and fold-outs."""
    rows = list(rows)
    columns = [{key: value for key, value in each.items() if key != 'folded'}
               if each.get('folded') and any(_at_once(cell) for row in rows if (cell := row['cells'].get(each['key']))) else each for each in columns]
    drawn = [each for each in columns if not each.get('folded')]
    on_a_phone(drawn, rows)
    wide = _wide(drawn, rows)
    columns = [{**{key: value for key, value in each.items() if key != 'wide'}, **({'wide': wide[each['key']]} if each['key'] in wide else {})} for each in columns]
    if sorting is not None:
        columns = [{**each, 'sort': head} if (head := sorting.head(each['key'])) else each for each in columns]
    return {'label': str(label), 'columns': columns, 'rows': rows, 'actionsLabel': _('Actions'), 'moreLabel': _('More'),
            'openLabel': _('Details')}


def group(key, title, rows, chips=(), meta=None):
    """A group of a list's rows, drawn as a plate of its own with its own table of the shared columns (ListPage.tsx
    `groups`): its title, chips beside it, a meta line, and the keys of its rows (each a `row` of the table)."""
    return {'key': str(key), 'title': str(title), 'chips': list(chips), 'meta': None if meta is None else str(meta),
            'rows': [str(each) for each in rows]}


def choice(name, label, chosen, options, groups=(), often=None):
    """A filter: a select named `name` (its label for a screen reader), `options` as (value, label) pairs (the first is
    "All …"), `groups` as (group label, options) for options under a heading (an empty group left out). `often`: whether it is one
    of the two or three used most, which stand in the toolbar's one line (core.folded.often); None: the rule says."""
    pairs = lambda each: [{'value': str(value), 'label': str(text)} for value, text in each]   # noqa: E731
    return {'kind': 'select', 'name': name, 'label': str(label), 'value': str(chosen or ''), 'options': pairs(options),
            'groups': [{'label': str(group), 'options': pairs(items)} for group, items in groups if items],
            **_often(often)}


def _often(often):
    return {} if often is None else {'often': bool(often)}


def day(name, label, value, often=None):
    """A filter of one day, typed the European way: the box core.widgets.DayInput draws, with its example."""
    from django.utils import formats
    from .widgets import EXAMPLE
    return {'kind': 'day', 'name': name, 'label': str(label), 'value': formats.localize_input(value) if value else '',
            'placeholder': formats.localize_input(EXAMPLE.date()), 'options': [], 'groups': [], **_often(often)}


def check(name, label, checked, often=None):
    """A filter that is on or off: a check box named `name` sending 1 when it is ticked ("Show voided")."""
    return {'kind': 'check', 'name': name, 'label': str(label), 'value': '1' if checked else '', 'options': [],
            'groups': [], **_often(often)}


def tabs(label, items):
    """Link tabs: (href, label, count or None, current) for each view of the list."""
    return {'label': str(label), 'tabs': [{'href': href, 'label': str(text), **({'count': str(count)} if count is not None
                                                                              else {}), 'current': bool(current)}
                                          for href, text, count, current in items]}


def links(pairs):
    return [{'href': href, 'label': str(label)} for href, label in pairs if href]


def notice(key, tone, text, link=None, more=(), items=(), detail=''):
    """What needs a person today (critical or warning), over the work: one sentence, and the `link` (href, label) that leads to
    doing something about it, with `more` such links after it. What it is about (`items`, a line each: its words, or (words, href)) and a
    further sentence (`detail`) stand behind "Which (2)" or "Why" in the notice itself. What only explains is a `how`, a file or another
    page a `foot`."""
    if tone not in TONES:
        raise ValueError(f'no notice tone {tone!r}')
    items = [{'text': str(item[0]), 'href': item[1] or None} if isinstance(item, tuple) else {'text': str(item), 'href': None}
             for item in items]
    said = {'key': key, 'tone': tone, 'text': str(text)}
    if ways := links([*([link] if link else []), *more]):
        said['links'] = ways
    if items or detail:
        said['which'] = {'label': _('Which (%(count)s)') % {'count': len(items)} if items else _('Why'), 'items': items,
                         'text': str(detail)}
    return said


def at_the_server(user, text):
    """(text, link) of a `notice` only an administrator can act on: the way to the Server page for who may open it, who finds there what to
    do; anybody else is told whom to tell."""
    address = ui.url_open(user, 'core:server')
    return (text, (address, _('Server'))) if address else (f"{text} {_('Tell an administrator.')}", None)


def over(notices, most=IN_SIGHT):
    """A page's notices, worst first, and what of them stands behind "3 more" in the same place: all past the first `most`, but
    never a critical one; the button says the worst tone behind it. Every page's notices go through here."""
    notices = sorted((each for each in notices if each), key=lambda each: TONES.index(each['tone']))
    shown = max(most, sum(each['tone'] == 'critical' for each in notices))
    behind = notices[shown:]
    return {'notices': notices,
            'noticesMore': {'after': shown, 'tone': behind[0]['tone'],
                            'label': ngettext('%(count)s more warning', '%(count)s more warnings', len(behind)) % {'count': len(behind)}}
            if behind else None}


def how(text, title='', figures=True, items=()):
    """A part of what explains a page (`explained`): how a figure is worked out, or (`figures` False) what the page is for and
    how it is used; `title` the name of what it explains, `items` what it holds of, a line each."""
    return {'title': str(title), 'text': str(text), 'items': [str(item) for item in items if item], 'figures': bool(figures)}


def hows(parts, figures=True):
    """[`how`] of (name, words) pairs: an app's explanation as its words module keeps it."""
    return [how(text, title, figures) for title, text in parts]


def explained(columns=(), parts=()):
    """What explains a table or a plate, behind one button at its foot: its columns' `help` by their names, then `parts`
    (`how`). None when there is nothing to explain."""
    said = [*(how(each['help'], each['label']) for each in columns if each.get('help')), *(each for each in parts if each and (each['text'] or each['items']))]
    if not said:
        return None
    return {'label': _('How it is worked out') if any(each['figures'] for each in said) else _('About this page'),
            'parts': [{key: each[key] for key in ('title', 'text', 'items')} for each in said]}


def foot(text, *pairs):
    """A line under the table: a file of what it lists, where else to look; `pairs` its links (href, label), an empty one left out."""
    return {'text': str(text), 'links': links(pairs)}


def ways_left(props):
    """[{href, label}] of a page's props that still work when its list cannot be drawn (templates/ui/_lost.html): the links under the
    table (the file of what it lists, where else to look). What the page's head offers is drawn by the server and stands anyway."""
    return [link for line in props.get('foot') or () for link in line['links']]


def pager(page, pager_query):
    """The pager of a list page (crud/_pager.html's words): None for one page; else the range, the page and the
    previous/next links, each keeping the query (`pager_query`, without page=). Every list-page island's props use it: a
    tab's (list_props) and a page's that is not a tab (sensors/pages.py)."""
    if page is None or page.paginator.num_pages <= 1:
        return None
    at = f'?{pager_query}&page=' if pager_query else '?page='
    return {
        'label': _('Pages'),
        'range': _('%(first)s–%(last)s of %(total)s') % {'first': page.start_index(), 'last': page.end_index(),
                                                         'total': page.paginator.count},
        'page': _('Page %(number)s of %(total)s') % {'number': page.number, 'total': page.paginator.num_pages},
        'previous': {'href': f'{at}{page.previous_page_number()}', 'label': _('Previous')} if page.has_previous() else None,
        'next': {'href': f'{at}{page.next_page_number()}', 'label': _('Next')} if page.has_next() else None,
    }


def page_props(request, *, label, columns, rows, filters=(), notices=(), empty, page=None, pager_query='', groups=None,
               tabs=None, lines=(), add=None, others=(), keep=(), table_label=None, sections=(), charts=None, cards=None, across=False,
               sorting=None, count=None, how=(), foot=()):
    """The list-page island's props of a page that is not a tab (`list_props` is a tab's): its link tabs (`tabs`), filters
    (a GET form, `filters` as `choice`, `day`, `check`; what else the address holds is sent again, and `keep` (name,
    value) whatever it says), the page head's main action (`add`: (href, label)) and its `others` (ui/_head_actions.html), notices
    (`notice`), `lines` above the table (how many, how much: one short line), what explains it (`how`) and the lines under it
    (`foot`), the table (in `groups`
    when given; `table_label` its accessible name, else `label`), what is said when there is no row (`empty`: a title, or
    the whole {title, text, link, add}), the pager, `sections` (`section`) drawn above the table, `charts`
    (core.chartprops.charts) drawn above the sections, `cards` (`cards`: the rows as cards), and `across`: the table is read
    across (a day's figures against the day before's), so a phone keeps it a table instead of a card a row (ds.css).
    `sorting` (core.query.Sorting) makes the heads it knows links; `count` is (rows shown, rows there are, and the page's own words for the first) (`counted`)."""
    return {
        'csrfToken': get_token(request),
        'tabs': tabs,
        'head': head(add and {'href': add[0], 'label': str(add[1])}, others),
        'toolbar': bar(request, label, filters, keep=keep, sorting=sorting, columns=columns, count=counted(*count) if count else None),
        **over(notices),
        'lines': [str(line) for line in lines if line],
        'foot': [each for each in foot if each],
        'how': explained(columns, how),
        'table': {**table(table_label or label, columns, rows, sorting), **({'across': True} if across else {})},
        'groups': groups,
        'empty': empty if isinstance(empty, dict) else {'title': str(empty), 'text': None, 'link': None, 'add': None},
        'pager': pager(page, pager_query),
        'sections': list(sections),
        **({'charts': charts} if charts else {}),
        **({'cards': cards} if cards is not None else {}),
    }


def head(main, others=()):
    """A page's actions in its head (templates/ui/_head_actions.html, drawn by the server: crud/list_next.html): its one main action
    ({href, label}) and those beside it."""
    return {'main': main or None, 'others': list(others)}


def section(key, title, columns, rows, lines=(), how=()):
    """A table of its own above a page's list, in a plate of its title with its lines (Sea-lice counts' weekly averages
    over the counts) and what explains it (`how`) at its foot: `columns` and `rows` as the list's (`column`, `row`)."""
    on_a_phone(columns, rows)
    return {'key': key, 'title': str(title), 'lines': [str(line) for line in lines if line], 'columns': columns,
            'rows': rows, 'how': explained(columns, how)}


def counted(shown, there_are, said=None):
    """How many rows a list shows (in the list's own words, if it has any: `said`), and how many its search and filters leave out,
    never unsaid: both counted among what the person may see, so the figure tells of no record hidden from them."""
    if said is not None:
        left = there_are - shown
        return {'text': _('%(said)s · %(left)s filtered away') % {'said': said, 'left': left} if left > 0 else str(said), 'left': left > 0}
    if shown >= there_are:
        return {'text': _('%(count)s in all') % {'count': shown}, 'left': False}
    return {'text': _('Showing %(shown)s of %(count)s (%(left)s filtered away)') % {
        'shown': shown, 'count': there_are, 'left': there_are - shown}, 'left': True}


def bar(request, label, filters, search=None, keep=(), sorting=None, columns=(), count=None):
    """The toolbar of a list, one line (ListPage's ListToolbar; templates/ui/_toolbar.html on the server): `label` its accessible
    name, the `search`, its `filters` (`choice`, `day`, `check`), those used most in the line and the others behind "Filters (n)",
    what is in force as chips that can be taken off one by one (core/folded.py), and on a phone, whose cards have no heads, the
    sorting of the `columns`. `keep` ((name, value)) and what else the address holds are sent again. `count`: `counted`. Every
    list's toolbar is made here."""
    filters = folded.often(list(filters))
    shown = {'page', ui.PARAM, *(each['name'] for each in filters), *(key for key, _value in keep), *([search['name']] if search else ())}
    order = sorting.choice(columns) if sorting is not None else None
    if order is not None:
        shown.add(order['name'])
    fold = folded.toolbar(filters, request.GET, search)
    if fold is not None and fold['label'] is None and order is not None:
        fold['label'] = order['label']              # a phone's button for the sorting alone
    kept = [*keep, *((key, value) for key, values in request.GET.lists() if key not in shown for value in values)]
    return {'label': str(label), 'search': search, 'keep': [{'name': name, 'value': str(value)} for name, value in kept],
            'filters': filters, 'fold': fold, 'sort': order, 'submit': _('Apply'),
            'count': count}


def toolbar(view, context, filters, keep=(), sorting=None, columns=(), count=None):
    """A tab's toolbar (`bar`): the search of its records, and its filters."""
    r = view.resource
    search = _('Search %(plural)s') % {'plural': r.plural}
    return bar(
        view.request, search, filters,
        search={'name': 'q', 'value': context.get('query', ''), 'label': search,
                'placeholder': str(r.search_placeholder) if r.search_placeholder else search},
        keep=keep, sorting=sorting, columns=columns, count=count)


def main_action(view, context):
    """A tab's main action, for the page's head: its New record, for who may make one."""
    return {'href': context['create_url'], 'label': _('Add %(name)s') % {'name': view.resource.name}} if context.get('can_add') else None


def empty(view, context):
    """What an empty list says (crud/list.html): none matching the search or the filters with the way back, or none yet with
    what to do."""
    r, query = view.resource, context.get('query', '')
    if query:
        return {'title': _('No %(plural)s match “%(query)s”') % {'plural': r.plural, 'query': query},
                'text': _('Try another search.'),
                'link': {'href': context['list_url'], 'label': _('Show all %(plural)s') % {'plural': r.plural}}, 'add': None}
    if context.get('filtered_out'):
        return {'title': _('No %(plural)s match these filters') % {'plural': r.plural}, 'text': None,
                'link': context.get('way_back'), 'add': None}
    return {'title': _('No %(plural)s yet') % {'plural': r.plural},
            'text': str(r.empty_text) if r.empty_text else _('Add the first %(name)s.') % {'name': r.name},
            'link': None,
            'add': {'href': context['create_url'], 'label': _('Add %(name)s') % {'name': r.name}} if context.get('can_add') else None}


def list_props(view, objects, context):
    """Everything the list-page island draws for `view` (a core.crud.ListView) over the rows it read (`objects`, this
    page's) and the context the classic page gets (`context`: query, page, pager_query and the tab's filter values)."""
    r, request = view.resource, view.request
    listed, sorting = r.list_rows(view, objects, context), context.get('sorting')
    return {
        'csrfToken': get_token(request),
        'tabs': listed.get('tabs'),
        'head': head(main_action(view, context), listed.get('others', ())),
        'toolbar': toolbar(view, context, r.list_filters(view, context), sorting=sorting, columns=listed['columns'],
                           count=counted(*context['shown_of']) if context.get('shown_of') else None),
        **over(listed.get('notices', ())),
        'lines': [str(line) for line in listed.get('lines', ())],
        'foot': [each for each in listed.get('foot', ()) if each],
        'how': explained(listed['columns'], listed.get('how', ())),
        'table': table(r.title(view.mount), listed['columns'], listed['rows'], sorting),
        'timeline': listed.get('timeline'),
        # a tab's rows in groups (Water limits: a plate per species) or as cards (Sites), only when it draws them so
        **{key: listed[key] for key in ('groups', 'cards') if listed.get(key)},
        'empty': empty(view, context),
        'pager': pager(context.get('page'), context.get('pager_query', '')),
    }


def opens(view, context, obj, may=True):
    """Where a record's name in its list leads: its edit page for who may edit it (`may`: the list's own rule about the
    record, a built-in template), else its read page (core.crud.DetailView)."""
    editable = may and context.get('can_change') and view.resource.allowed(view.request, obj, 'change')
    return view.url('edit' if editable else 'detail', obj.pk)


def title(view, context, obj, text, sub=()):
    """The first cell of a tab's row: the record's name, a link to its page (`opens`), and its sub-lines."""
    return cell(text, href=opens(view, context, obj), strong=True, sub=sub)


def edit_delete(view, context, obj, name):
    """A row's Edit and Delete, each only for a person who may: the record's edit
    page and its delete confirmation. Before them Copy, on a tab whose records can be copied (Resource.copies)."""
    r, request = view.resource, view.request
    actions = []
    if context.get('can_add') and r.copies():
        actions.append(link(view.copy_url(obj), _('Copy %(name)s') % {'name': name}, 'plus', word=_('Copy')))
    if context.get('can_change') and r.allowed(request, obj, 'change'):
        actions.append(link(view.url('edit', obj.pk), _('Edit %(name)s') % {'name': name}, 'pencil', word=_('Edit')))
    if context.get('can_delete') and r.allowed(request, obj, 'delete'):
        actions.append(link(view.url('delete', obj.pk), _('Delete %(name)s') % {'name': name}, 'trash', danger=True, word=_('Delete')))
    return actions
