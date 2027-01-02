"""Access areas as data: the parts of the console a role can be given and which of the model's
standard permissions (view/add/change/delete) each offers. The project's areas live in
config/access.py; the role form shows them as a matrix (core.forms.PermissionMatrix).

Create, Edit and Delete include Read: a role that may edit sites may also see them; so does Names on site. Crew, All production and
Everyone include nothing: they widen whose rows the role's other rights reach (HR's Production manager preset holds All
production without Read on the people lists, and keeps it that way when it is saved in the matrix). Permissions no
area offers (roles and users among them) cannot be given to a role, so only the platform admin has
them."""
from dataclasses import dataclass
from functools import reduce
from operator import or_

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import Permission
from django.db.models import Q
from django.utils.module_loading import import_string
from django.utils.translation import gettext_lazy as _

from . import navigation
from .text import lower

# The matrix columns: (action, column label). `all` ("Everyone") is offered by the one area whose rows are
# scoped to a relationship (HR's Employees): a role without it reaches only the rows its holder's relationship
# gives (Resource.scoped), a role with it reaches every row. It includes no other right (INCLUDES_READ). Two more columns
# widen HR's rows for production: `crew` (Shift schedule: a production worker also sees the name and shift of the people
# in their own department) and `all_production` (Employees: every production person, never the office's). Each is
# offered by its one area; the other rows have an empty cell there. `on_site` (Attendance) shows every name on the list of
# people on site, for an evacuation, whoever the reader's people are. `notify` (Regulatory reports) records that Mattilsynet was told
# of a health event (reports/notice.py): an act, which opens nothing of its area.
ACTIONS = [('view', _('Read')), ('add', _('Create')), ('change', _('Edit')), ('delete', _('Delete')),
           ('crew', _('Crew')), ('all_production', _('All production')), ('oversee', _('Oversee')),
           ('on_site', _('Names on site')), ('all', _('Everyone')), ('notify', _('Notify'))]
READ = 'view'
ALL = 'all'
# The actions that include Read on their area: the list of Names on site is opened from the area's own page. The others widen
# rows (crew, all_production, all, oversee) and include nothing.
INCLUDES_READ = ('add', 'change', 'delete', 'on_site')
# The widening columns that are read on their own area's page, through its Read: Crew is drawn only under one's own week on
# the Shift schedule, so Read beside it is how it works at all (the Production worker preset), never a Read left over from
# the old matrix rule. The others (all_production, all) widen other areas' rows and stand without Read on their area.
OWN_PAGE = ('crew',)


@dataclass(frozen=True)
class Area:
    label: str            # _('Sites'), translatable text
    model: str            # 'farm.Site'
    actions: tuple = ('view', 'add', 'change', 'delete')
    # What the area's rights also reach that its name does not say, in a sentence for whoever grants it: the role matrix
    # prints it under the area (an experiment's and a report's pages show farm figures without the farm areas' Read).
    note: str = ''
    # The duties a widening column may touch, said as information where the platform admin grants it, never a block
    # (owner amendment C1): printed under the area after its note.
    duties: str = ''

    def perm(self, action):
        meta = apps.get_model(self.model)._meta
        return f'{meta.app_label}.{action}_{meta.model_name}'

    @property
    def group(self):
        """The matrix section: where the area's page sits in the menu, 'Company · Facility'."""
        return navigation.place(self.perm(READ)).path


def areas():
    return import_string(settings.ACCESS_AREAS)


def perm_name(permission):
    """'farm.view_site' for a Permission row, as user.has_perm spells it."""
    return f'{permission.content_type.app_label}.{permission.codename}'


def permissions():
    """The Permission rows the matrix offers."""
    names = [area.perm(action).split('.') for area in areas() for action in area.actions]
    condition = reduce(or_, (Q(content_type__app_label=app, codename=codename) for app, codename in names),
                       Q(pk__in=[]))
    return Permission.objects.filter(condition).select_related('content_type')


def implied(names):
    """The permission names plus Read on every area for which a right that includes it (INCLUDES_READ) is chosen."""
    names = set(names)
    for area in areas():
        if READ in area.actions and any(area.perm(action) in names for action in area.actions
                                        if action in INCLUDES_READ):
            names.add(area.perm(READ))
    return names


def summary(permissions):
    """What the permissions allow, area by area: 'Sites: read, create; Activity log: read'."""
    return summary_of({perm_name(permission) for permission in permissions})


def summary_of(names):
    """`summary` of permission names ('farm.view_site')."""
    parts = []
    for area in areas():
        allowed = [lower(label) for action, label in ACTIONS
                   if action in area.actions and area.perm(action) in names]
        if allowed:
            parts.append(f'{area.label}: {", ".join(allowed)}')
    return '; '.join(parts)


@dataclass(frozen=True)
class Holding:
    """Rights and nobody: what the menu asks of a person, answered for whoever holds these rights and no others. No account
    stands behind it, so nothing of anybody's (their team, their experiments, their messages) can be read through it."""
    names: frozenset

    def has_perm(self, name):
        return name in self.names


@dataclass(frozen=True)
class Opened:
    """A page of the menu, or an area without a page, with what may be done there (the matrix's words) and what to know."""
    label: str
    area: str                # the area its rights are ticked under, when the page is not called so (Feed plan: Storage)
    done: list
    notes: list


def opened_by(names):
    """What rights open, for paper: {'pages': [(the menu's heading, [Opened])], 'beside': [Opened], 'unknown': [name]}.
    `pages` is what the menu itself opens (navigation.opens) with the actions the matrix gives under each page's area; `beside`
    the rights that widen other pages and open none of their own (Experiments: Oversee without Read); `unknown` rights the
    matrix does not offer, which a role can only have got outside it: said, never left out."""
    holder = Holding(frozenset(names))
    by_read = {area.perm(READ): area for area in areas() if READ in area.actions}
    held = {area.model: [label for action, label in ACTIONS
                         if action in area.actions and holder.has_perm(area.perm(action))] for area in areas()}
    said, pages = set(), {}
    for place in navigation.opens(holder):
        entry, area = place.entry, by_read.get(place.entry.perm)
        notes = []
        if entry.hidden:
            notes.append(_('Reached from another page: it has no line in the menu.'))
        elif entry.show_when:
            notes.append(entry.show_note)
        if area is not None and area.model not in said:
            said.add(area.model)                                # an area's own notes once, under the first of its pages
            notes += [note for note in (area.note, area.duties) if note]
        pages.setdefault(str(place.path), []).append(Opened(
            entry.label, area.label if area is not None and str(area.label) != str(entry.label) else '',
            held[area.model] if area is not None else [dict(ACTIONS)[READ]], notes))
    offered = {area.perm(action) for area in areas() for action in area.actions}
    return {'pages': list(pages.items()),
            'beside': [Opened(area.label, '', held[area.model], [area.duties] if area.duties else []) for area in areas()
                       if held[area.model] and area.model not in said],
            'unknown': sorted(holder.names - offered)}


def require(user, *perms):
    """A service's own check of who asks (the data-layering audit, L-6): PermissionDenied unless `user` is an active
    account holding every one of `perms`. A service that writes for a person asks it first, so a caller that is not
    the page (a command, a worker, a future API) cannot skip the right the page asks for. The one implementation:
    messaging's services, the farm's and the others call it."""
    _refuse_unless(user, all, perms)


def require_any(user, *perms):
    """As `require`, for a write any one of `perms` allows (a recurring task's plan, made again after it is created or
    changed)."""
    _refuse_unless(user, any, perms)


def _refuse_unless(user, how, perms):
    if user is None or not user.is_active or not how(user.has_perm(perm) for perm in perms):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
