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


def column(key, label, numeric=False, help=''):
    """A column of the table; `help` says what its values mean or how they are worked out: behind the "?" of its head and, by
    its name, in "How it is worked out" at the table's foot (`explained`), the one place a phone's cards and paper have."""
    return {'key': key, 'label': str(label), 'numeric': bool(numeric), **({'help': str(help)} if help else {})}


def chip(kind, text):
    if kind not in CHIPS:
        raise ValueError(f'no chip kind {kind!r}')
    return {'kind': kind, 'text': str(text)}


def cell(text=None, *, href=None, strong=False, sub=(), chip=None, chips=(), gauge=None, details=None, pips=None,
         figure=False, more=None, alert=None):
    """One cell: its text (a link to `href`), a sub-line per item of `sub` (empty items left out), or a `chip`; a `gauge`
    (below) is drawn under the text; `details` (below) is drawn in place of the text, closed; `pips` (below) before it;
    `figure`: the text is the row's figure, drawn large (the meal board's next meal); `more` (a `details` too) is drawn
    closed under the text and its lines, for a long explanation the cell keeps (how a water value was worked out)."""
    said = {'text': None if text is None else str(text), 'href': href or None, 'strong': bool(strong),
            'chip': chip, 'chips': list(chips), 'sub': [str(item) for item in sub if item not in (None, '')]}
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


def link(href, label, icon, danger=False, labelled=False):
    """A row action that opens a page (the record's edit, its delete confirmation); `labelled` draws its word beside the
    icon (the meal board's Record meal, a record's Void)."""
    said = {'kind': 'link', 'href': href, 'label': str(label), 'icon': _icon(icon), 'danger': bool(danger)}
    if labelled:
        said['labelled'] = True
    return said


def post(href, label, icon, fields=(), danger=False, labelled=False):
    """A row action that posts at once (with the page's CSRF token), as the classic page's small form does; `labelled`
    draws its word beside the icon (an action that changes a safety state: Acknowledge, Resolve)."""
    said = {'kind': 'post', 'href': href, 'label': str(label), 'icon': _icon(icon), 'danger': bool(danger),
            'fields': [{'name': name, 'value': str(value)} for name, value in fields]}
    if labelled:
        said['labelled'] = True
    return said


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


def group(key, title, rows, chips=(), meta=None):
    """A group of a list's rows, drawn as a plate of its own with its own table of the shared columns (ListPage.tsx
    `groups`): its title, chips beside it, a meta line, and the keys of its rows (each a `row` of the table)."""
    return {'key': str(key), 'title': str(title), 'chips': list(chips), 'meta': None if meta is None else str(meta),
            'rows': [str(each) for each in rows]}


def choice(name, label, chosen, options, groups=()):
    """A filter: a select named `name` (its label for a screen reader), `options` as (value, label) pairs (the first is
    "All …"), `groups` as (group label, options) for options under a heading (an empty group left out)."""
    pairs = lambda each: [{'value': str(value), 'label': str(text)} for value, text in each]   # noqa: E731
    return {'kind': 'select', 'name': name, 'label': str(label), 'value': str(chosen or ''), 'options': pairs(options),
            'groups': [{'label': str(group), 'options': pairs(items)} for group, items in groups if items]}


def day(name, label, value):
    """A filter of one day, typed the European way: the box core.widgets.DayInput draws, with its example."""
    from django.utils import formats
    from .widgets import EXAMPLE
    return {'kind': 'day', 'name': name, 'label': str(label), 'value': formats.localize_input(value) if value else '',
            'placeholder': formats.localize_input(EXAMPLE.date()), 'options': [], 'groups': []}


def check(name, label, checked):
    """A filter that is on or off: a check box named `name` sending 1 when it is ticked ("Show voided")."""
    return {'kind': 'check', 'name': name, 'label': str(label), 'value': '1' if checked else '', 'options': [],
            'groups': []}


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
    """[{href, label}] of a page's props that still work when its list cannot be drawn (templates/ui/_lost.html): its Add link,
    and the links under the table (the file of what it lists, where else to look)."""
    add = (props.get('toolbar') or {}).get('add')
    return [*([add] if add else []), *(link for line in props.get('foot') or () for link in line['links'])]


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
               tabs=None, lines=(), add=None, keep=(), table_label=None, sections=(), charts=None, cards=None, across=False,
               how=(), foot=()):
    """The list-page island's props of a page that is not a tab (`list_props` is a tab's): its link tabs (`tabs`), filters
    (a GET form, `filters` as `choice`, `day`, `check`; what else the address holds is sent again, and `keep` (name,
    value) whatever it says), its Add link (`add`: (href, label)), notices (`notice`), `lines` above the table (how many, how
    much: one short line), what explains it (`how`) and the lines under it (`foot`), the table (in `groups`
    when given; `table_label` its accessible name, else `label`), what is said when there is no row (`empty`: a title, or
    the whole {title, text, link, add}), the pager, `sections` (`section`) drawn above the table, `charts`
    (core.chartprops.charts) drawn above the sections, `cards` (`cards`: the rows as cards), and `across`: the table is read
    across (a day's figures against the day before's), so a phone keeps it a table instead of a card a row (ds.css)."""
    shown = {each['name'] for each in filters} | {key for key, _value in keep} | {'page', ui.PARAM}
    return {
        'csrfToken': get_token(request),
        'tabs': tabs,
        'toolbar': bar(request, label, filters,
                       keep=[*keep, *((key, value) for key, value in request.GET.items() if key not in shown)],
                       add={'href': add[0], 'label': str(add[1])} if add else None),
        **over(notices),
        'lines': [str(line) for line in lines if line],
        'foot': [each for each in foot if each],
        'how': explained(columns, how),
        'table': {'label': str(table_label or label), 'columns': columns, 'rows': rows, 'actionsLabel': _('Actions'),
                  **({'across': True} if across else {})},
        'groups': groups,
        'empty': empty if isinstance(empty, dict) else {'title': str(empty), 'text': None, 'link': None, 'add': None},
        'pager': pager(page, pager_query),
        'sections': list(sections),
        **({'charts': charts} if charts else {}),
        **({'cards': cards} if cards is not None else {}),
    }


def section(key, title, columns, rows, lines=(), how=()):
    """A table of its own above a page's list, in a plate of its title with its lines (Sea-lice counts' weekly averages
    over the counts) and what explains it (`how`) at its foot: `columns` and `rows` as the list's (`column`, `row`)."""
    return {'key': key, 'title': str(title), 'lines': [str(line) for line in lines if line], 'columns': columns,
            'rows': rows, 'how': explained(columns, how)}


def bar(request, label, filters, search=None, keep=(), add=None):
    """The toolbar of a list-page island (ListPage's ListToolbar): `label` its accessible name, its `filters` (`choice`, `day`,
    `check`) with the button they stand behind on a phone (core/folded.py), the `search` and the `add` link when there is one, and
    `keep` ((name, value)) sent again with them. Every island's toolbar is made here."""
    return {'label': str(label), 'search': search, 'keep': [{'name': name, 'value': str(value)} for name, value in keep],
            'filters': list(filters), 'fold': folded.filters(filters, request.GET), 'submit': _('Filter'), 'add': add}


def toolbar(view, context, filters, keep=()):
    """A list's toolbar (ListPage's ListToolbar): the search, `filters` (choice, day) and what the address holds besides
    them sent again (a view, a tab; `keep`: (name, value) the form must send whatever the address says, a week), and the
    Add link. The classic list's words (crud/list.html)."""
    r, request = view.resource, view.request
    plural, name = r.plural, r.name
    shown = {'q', 'page', ui.PARAM, *(each['name'] for each in filters), *(key for key, _value in keep)}
    search = _('Search %(plural)s') % {'plural': plural}
    return bar(
        request, search, filters,
        search={'name': 'q', 'value': context.get('query', ''), 'label': search,
                'placeholder': str(r.search_placeholder) if r.search_placeholder else search},
        keep=[*keep, *((key, value) for key, value in request.GET.items() if key not in shown)],
        add={'href': context['create_url'], 'label': _('Add %(name)s') % {'name': name}} if context.get('can_add') else None)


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
    table = r.list_rows(view, objects, context)
    return {
        'csrfToken': get_token(request),
        'tabs': table.get('tabs'),
        'toolbar': toolbar(view, context, r.list_filters(view, context)),
        **over(table.get('notices', ())),
        'lines': [str(line) for line in table.get('lines', ())],
        'foot': [each for each in table.get('foot', ()) if each],
        'how': explained(table['columns'], table.get('how', ())),
        'table': {'label': str(r.title(view.mount)), 'columns': table['columns'], 'rows': table['rows'],
                  'actionsLabel': _('Actions')},
        'timeline': table.get('timeline'),
        # a tab's rows in groups (Water limits: a plate per species) or as cards (Sites), only when it draws them so
        **{key: table[key] for key in ('groups', 'cards') if table.get(key)},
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
    """A row's Edit and Delete, each only for a person who may (the classic list's pencil and bin): the record's edit
    page and its delete confirmation. Before them Copy, on a tab whose records can be copied (Resource.copies)."""
    r, request = view.resource, view.request
    actions = []
    if context.get('can_add') and r.copies():
        actions.append(link(view.copy_url(obj), _('Copy %(name)s') % {'name': name}, 'plus'))
    if context.get('can_change') and r.allowed(request, obj, 'change'):
        actions.append(link(view.url('edit', obj.pk), _('Edit %(name)s') % {'name': name}, 'pencil'))
    if context.get('can_delete') and r.allowed(request, obj, 'delete'):
        actions.append(link(view.url('delete', obj.pk), _('Delete %(name)s') % {'name': name}, 'trash', danger=True))
    return actions
