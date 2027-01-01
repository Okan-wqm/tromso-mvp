"""Company › Administration › Control centre: the whole program on one page for whoever runs it. Each area of the farm with what
needs a look now, how many kinds of record it keeps, how many of them can be seen, added, corrected and deleted on a page,
how many rows they hold and how many are deleted; then what no page does yet, and the last changes. An area opens on its
kinds of record, each with its page, its Add and its table in the database viewer, and the search finds a page, a kind of
record or a record wherever it is kept.

Nothing is worked out here that another page works out: what can be done with a kind of record is the data map's
(core.datamap.Paths, read from the routes, the tabs and each app's screens.py), the rows are the database viewer's counts,
what needs a look is each area's own reader (config.control). A reader that fails says so in its area and takes no
other area's answer with it."""
import logging
from dataclasses import dataclass, field
from functools import cache

from django.contrib.auth.decorators import permission_required
from django.http import Http404
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.http import require_safe

from . import audit, database, datamap, navigation, sealing
from .crud import Resource, render_page
from .find import matches
from .text import alphabetical, capfirst

log = logging.getLogger(__name__)
CRITICAL, WARNING, OK, NONE = 'critical', 'warning', 'ok', ''
RANK = {CRITICAL: 0, WARNING: 1, OK: 2, NONE: 3}
CHANGES = 6                 # the last log entries shown
FOUND = 5                   # the records shown of a kind the search finds; the rest are behind its list
CAPABILITIES = ('read', 'create', 'edit', 'delete')
# How a wrong record of a kind is put right, by what its pages do.
EDITED, VOIDED, KEPT, WRITTEN, MISSING = 'edited', 'voided', 'kept', 'written', 'missing'
MENDING = {EDITED: gettext_lazy('Corrected on its page'), VOIDED: gettext_lazy('Voided, and entered again'),
           KEPT: gettext_lazy('Stays as it was written'), WRITTEN: gettext_lazy('The program writes it'),
           MISSING: gettext_lazy('No page does it yet')}


@dataclass(frozen=True)
class Sign:
    """What of an area needs a look: how serious, in words, and the page that says more."""
    status: str
    text: str
    url: str = ''


@dataclass(frozen=True)
class Area:
    """config.control.AREAS: a part of the farm, the modules whose records are its, and what of it needs a look (`signs`:
    user -> [Sign], [] when nothing does, None for a person who may not read it)."""
    key: str
    label: str
    icon: str
    holds: tuple
    signs: object = None

    @property
    def models(self):
        return _models()[self.key]


@dataclass
class Kind:
    """A kind of record as an area's page lists it."""
    model: type
    table: object               # core.database.Table
    does: dict                  # {capability: whether a page does it}
    gaps: tuple                 # the capabilities no page has and one should
    mending: str
    counts: dict = field(default_factory=dict)
    page: dict = None           # page_of
    add: str = ''

    @property
    def name(self):
        return self.table.label

    @property
    def mended(self):
        return MENDING[self.mending]

    @property
    def deleted(self):
        """The deleted rows the page Deleted records lists; None for a kind it does not (a message its writer deleted is theirs)."""
        return self.counts['deleted'] if self.model in listed() else None


def areas():
    from config.control import AREAS
    return AREAS


@cache
def paths():
    """What can be done with each kind of record, and where: read from the code once, for the server's life."""
    return datamap.Paths()


@cache
def _models():
    """{area: [model]} of every table the database viewer shows."""
    held = {area.key: [] for area in areas()}
    for _label, tables in database.sections():
        for table in tables:
            held[area_of(table.model).key].append(table.model)
    return held


def listed():
    from .deleted import kinds
    return kinds()


def area_of(model):
    """The area a kind of record belongs to: by the module its model (a link's: the model that has it) is written in."""
    module = (model._meta.auto_created or model).__module__
    found = [area for area in areas() if any(module == each or module.startswith(f'{each}.') for each in area.holds)]
    if len(found) != 1:
        raise LookupError(f'{model._meta.label} ({module}) is in {len(found)} areas of config.control.AREAS: put its module in one.')
    return found[0]


@cache
def _resolved(model):
    """{'paths': {capability: [paths]}, 'verdicts'} of a kind of record; Django's own tables (people, roles) have no app that
    declares them: what their tabs do is all there is to say."""
    known = paths()
    return known.resolve(model._meta.label) if model._meta.label in known.models else {'paths': known.derived(model), 'verdicts': {}}


@cache
def _entry(model):
    """The menu line a kind of record is seen under: the first of its read pages that has one."""
    found = _resolved(model)['paths']['read']
    for route in (route for path in found for route in path['routes'] if route):
        entry = navigation.entry_for(route)
        if entry is not None and entry.url() != '/':
            return entry
    return None


def page_of(model, user):
    """{'label': the way through the menu to it, 'name', 'path': the menu above it, 'url'} of the page a kind of record is seen
    on, or None: for one only the database viewer shows, and for a person who may not open it."""
    entry = _entry(model)
    if entry is None or not entry.allowed_for(user):
        return None
    place = navigation.page(entry.url_name)
    return {'label': place.trail, 'name': entry.label, 'path': place.path, 'url': entry.url()}


def add_url(model, user):
    """The address of its New form, for a kind a tab adds and a person who may."""
    for tab in Resource.registry:
        if tab.model is model and tab.allows('add') and user.has_perm(tab.perm('add')):
            try:
                return reverse(tab.url_name('create'))
            except NoReverseMatch:          # a tab served under its parent only
                continue
    return ''


def kind_of(table, user, counted=True):
    resolved = _resolved(table.model)
    does = {capability: bool(resolved['paths'][capability]) for capability in CAPABILITIES}
    gaps = tuple(capability for capability in CAPABILITIES if not does[capability]
                 and getattr(resolved['verdicts'].get(capability), 'kind', '') == 'gap')
    mending = (EDITED if does['edit'] else VOIDED if does['delete'] else MISSING if 'edit' in gaps or 'delete' in gaps
               else KEPT if does['create'] else WRITTEN)
    return Kind(table.model, table, does, gaps, mending, table.counts(quick=True) if counted else {}, page_of(table.model, user),
                add_url(table.model, user))


def kinds_of(area, user, counted=True):
    mine = set(area.models)
    return sorted((kind_of(table, user, counted) for _label, tables in database.sections() for table in tables
                   if table.model in mine), key=lambda kind: alphabetical(kind.name))


def signs_of(area, user):
    """(the area's status, [Sign]): NONE for one nothing watches and for one the person may not read."""
    if area.signs is None:
        return NONE, []
    try:
        found = area.signs(user)
        if found is None:
            return NONE, []
        return (min((sign.status for sign in found), key=RANK.__getitem__), found) if found else (OK, [])
    except Exception:
        log.exception('Control centre: what of %s needs a look could not be read', area.key)
        return CRITICAL, [Sign(CRITICAL, _('Could not be read'))]


def _totals(kinds):
    return {'kinds': len(kinds), **{capability: sum(kind.does[capability] for kind in kinds) for capability in CAPABILITIES},
            'rows': sum(kind.counts['rows'] for kind in kinds), 'estimated': any(kind.counts['estimated'] for kind in kinds),
            'more': any(kind.counts.get('more') for kind in kinds),
            'deleted': sum(kind.deleted or 0 for kind in kinds)}


def state(user):
    """The page: every area, those that need a look first, and the whole."""
    lines, whole = [], []
    for area in areas():
        kinds = kinds_of(area, user)
        status, signs = signs_of(area, user)
        whole += kinds
        lines.append({'area': area, 'status': status, 'signs': signs, **_totals(kinds)})
    lines.sort(key=lambda line: RANK[line['status']])
    return {'lines': lines, 'total': _totals(whole), 'missing': missing(whole),
            'looks': [line for line in lines if line['status'] in (CRITICAL, WARNING)]}


def missing(kinds):
    """What no page does and one should, in the words of config.control.GAPS."""
    from config.control import GAPS
    return [{'kind': kind, 'words': GAPS.get(kind.model._meta.label, MENDING[MISSING])} for kind in kinds if kind.gaps]


# ---- the search ----------------------------------------------------------------------------------------------------------
def search(request, text):
    """What `text` is found in: the pages of the person's menu, the kinds of record, and the records, each through its tab's
    own search and the rows the person may reach there."""
    user = request.user
    pages = [{'label': place.trail, 'url': place.entry.url()} for place in navigation.opens(user)
             if place.entry.shown_to(user) and matches(text, str(place.entry.label), str(place.group.label))]
    kinds = [kind for area in areas() for kind in kinds_of(area, user, counted=False)
             if matches(text, kind.name, str(kind.model._meta.verbose_name), kind.table.name)]
    return {'pages': pages, 'kinds': kinds, 'records': _records(request, text)}


def _records(request, text):
    found, asked = [], set()
    for tab in Resource.registry:
        if tab.model is None or tab.model in asked or not tab.search_fields or not request.user.has_perm(tab.perm('view')):
            continue
        entry = navigation.entry_for(reverse(tab.url_name('list')))
        if entry is None or not entry.allowed_for(request.user) or navigation.refused(request.user, entry.url()):
            continue
        asked.add(tab.model)
        rows = list(tab.search(tab.scoped(request, tab.queryset()), text)[:FOUND + 1])
        sealing.note_reads([row.pk for row in rows[:FOUND]], 'core:control')
        if rows:
            found.append({'kind': capfirst(tab.plural), 'url': reverse(tab.url_name('list')), 'more': len(rows) > FOUND,
                          'records': [{'name': str(row), 'url': reverse(tab.url_name('detail'), args=[row.pk])}
                                      for row in rows[:FOUND]]})
    return found


# ---- the pages -----------------------------------------------------------------------------------------------------------
def _allowed(view):
    return permission_required(database.PERMISSION, raise_exception=True)(require_safe(view))


@_allowed
def control(request):
    """The page: its search, and the board, which it asks for once it stands; or what `?q=` is found in."""
    text = ' '.join(request.GET.get('q', '').split())
    context = {'title': _('Control centre'), 'eyebrow': _('Administration'), 'q': text}
    if text:
        return render_page(request, 'core/control_found.html', {**context, **search(request, text)})
    return render_page(request, 'core/control.html', {**context, 'areas': areas()})


@_allowed
def control_board(request):
    """The board: every area read and every table counted, at one moment (it says which); asked for once, not again and again."""
    changes = list(audit.readable(request.user)[:CHANGES]) if request.user.has_perm('core.view_auditlog') else None
    if changes:
        sealing.note_reads([entry.entity_id for entry in changes], 'core:control_board')
    response = render(request, 'core/_control_board.html', {'now': timezone.now(), **state(request.user), 'changes': changes})
    response['Cache-Control'], response['X-Poll-Next'] = 'no-store', ''
    return response


SHOWS = ('', 'look', 'deleted', 'empty')


@_allowed
def control_area(request, key):
    """An area's kinds of record, each with its page, what is done when one is wrong, and its table."""
    area = next((area for area in areas() if area.key == key), None)
    if area is None:
        raise Http404
    kinds = kinds_of(area, request.user)
    groups = {'': kinds, 'look': [kind for kind in kinds if kind.gaps], 'deleted': [kind for kind in kinds if kind.deleted],
              'empty': [kind for kind in kinds if not kind.counts['rows']]}
    show = request.GET.get('show', '') if request.GET.get('show', '') in SHOWS else ''
    status, signs = signs_of(area, request.user)
    words = {'': _('All'), 'look': _('Not on a page yet'), 'deleted': _('With deleted records'), 'empty': _('Nothing recorded yet')}
    return render_page(request, 'core/control_area.html', {
        'title': area.label, 'eyebrow': _('Control centre'), 'area': area, 'kinds': groups[show], 'show': show, 'status': status,
        'signs': signs, 'total': _totals(kinds), 'missing': missing(kinds),
        'tabs': [(each, words[each], len(groups[each]), each == show) for each in SHOWS if groups[each] or not each or each == show]})
