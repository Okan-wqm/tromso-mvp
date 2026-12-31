"""Experiment confidentiality, the provider of core.sealing: what a sealed cell is (the view `experiment_cells`), who is
granted what (the team and the shares), and the seals of the experiments' own records.

Who is granted what is defined once, by two querysets (`_members`, `_shares`) and the closure of the parts: the results
come with the data, the design and the systems; the data with the design and the systems; the water with the systems.
The seal's predicate reads them as subqueries inside the statement that reads the rows (`hidden_work`), with the person
read when the statement is compiled (core.sealing.Viewing), so narrowing costs no query of its own and a queryset built
earlier is never bound to anyone; Python's decisions on an experiment's own pages load them once per request (`load`)."""
import hashlib
import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import BooleanField, ExpressionWrapper, IntegerField, Q, Value
from django.db.models.functions import Now

from core import sealing

from .models import Experiment, ExperimentShare, Member, SealedCell

# What each part brings with it (read at read time, never stored).
CLOSURE = {'results': ('data', 'design', 'systems'), 'data': ('design', 'systems'), 'water': ('systems',)}
# The part an experiment's own page asks for its shell (the code, the name, the lead): any live grant gives it.
SHELL = 'shell'
OVERSEE = ('experiments', 'oversee_experiment')


def closure(parts):
    """The parts and what they bring with them."""
    found = set(parts)
    for part in parts:
        found.update(CLOSURE.get(part, ()))
    return found


def granting(part):
    """The parts whose share gives `part` (the closure read backwards)."""
    return sorted(each for each in sealing.PARTS if part in closure([each]))


def live():
    """The condition on a member or a share of being live: at the moment the query runs, on the database's clock, the
    one clock a window is judged on (a share's start is written by it: ExperimentShare.valid_from). No moment is taken
    from the code: on the code's clock a share given a moment ago read "not yet valid" whenever the two clocks
    disagreed (run 47710881272), and a queryset built earlier never keeps an old moment."""
    now = Now()
    return (Q(valid_from__isnull=True) | Q(valid_from__lte=now)) & (Q(valid_until__isnull=True) | Q(valid_until__gt=now))


def ending(days):
    """The condition on a live share of ending within `days` days of the moment the query runs, on `live`'s clock."""
    return Q(valid_until__lte=Now() + timedelta(days=days))


def today(site):
    """Today on the clock of `site` (an experiment's, a cell's) as the seal reads it (core.sealing.cell_today): the one
    day every rule about a trial's cells takes as today: a tank's last day ("yesterday at the earliest"), a
    replacement's first, days passed that a seal would take, day 0 come, the overview, the deviations and the tanks'
    cards. A day made anywhere else in the cells' code is refused (experiments.tests.test_one_clock, OneDayTests)."""
    from farm.models.site import zone_of
    return sealing.cell_today(zone_of(site))


def _person(user_id):
    """A person's id as every grant lookup compares it: the id, `Viewing('user')` (read when the statement runs), or, for
    a viewer with no id (an anonymous visitor, `as_viewer(AnonymousUser())`), a bound NULL, which equals no row. Never
    None itself: Django compiles `= None` to IS NULL, which every share to a role (its person is NULL) and, through the
    roles' join, every share to a person matched, so a viewer with no id read every shared part (REVIEW-6 F6-1). A
    viewer with no id holds no team place and no share; experiments.tests.test_viewer_without_id holds every lookup on a
    person here to it."""
    return Value(None, output_field=IntegerField()) if user_id is None else user_id


def _members(user_id):
    """The person's live team places."""
    return Member._base_manager.filter(live(), user_id=_person(user_id))


def _shares(user_id):
    """The live shares the person holds, given to them or to one of their roles."""
    return ExperimentShare._base_manager.filter(live(), Q(user_id=_person(user_id)) | Q(group__user=_person(user_id)),
                                                revoked_at__isnull=True)


def _seen(user_id, part):
    """The condition on an experiment that the person reads its `part` (for the shell: any part): its team, or a live
    share of a part that gives it. `user_id` may be sealing.Viewing('user'), read when the statement runs."""
    members, shares = _members(user_id), _shares(user_id)
    if part != SHELL:
        shares = shares.filter(part__in=granting(part))
    return Q(pk__in=members.values('experiment_id')) | Q(pk__in=shares.values('experiment_id'))


def barred_audiences(is_super):
    """THE audience rule (architecture audit 2026-11-26, M-13): the audiences of the experiments a person reads only as
    one of its team or with a share of it: for the platform admin the private ones alone (owner amendment C4), for
    anyone else every audience but open. The seal's statement (`hidden_work`), the change token (`reach`), the viewer
    (`load`, `in_team`), the read log (`note_reads`) and the services read it here; core/tests_sealing.py's RULE_OWNERS
    holds it."""
    if is_super:
        return (Experiment.Audience.PRIVATE,)
    return tuple(audience for audience in Experiment.Audience if audience != Experiment.Audience.OPEN)


def hidden_work(part):
    """The ids of the experiments whose `part` whoever is looking may not read (a subquery, read when the statement
    runs): those of a barred audience (`barred_audiences`) that are not theirs to read."""
    admin = Q(sealing.Viewing('super'))
    rows = Experiment._base_manager.filter((admin & Q(audience__in=barred_audiences(True)))
                                           | (~admin & Q(audience__in=barred_audiences(False))))
    return rows.exclude(_seen(sealing.Viewing('user'), part)).values('pk')


def holders():
    """THE people who hold Oversee (the role matrix), as Django's own permission check reads it: active, the right given
    to them or to one of their roles. Every SQL reading of Oversee is this one (review 3, S10)."""
    app, codename = OVERSEE
    right = {'content_type__app_label': app, 'codename': codename}
    # The platform admin is never an overseer, as in Python (`holds_oversee`; review 4, L6).
    return get_user_model()._base_manager.filter(
        Q(**{f'user_permissions__{key}': value for key, value in right.items()})
        | Q(**{f'groups__permissions__{key}': value for key, value in right.items()}), is_active=True,
        is_superuser=False)


def holds_oversee(user):
    """Whether `user` holds Oversee, in Python (their rights as Django has read them for the request): the platform
    admin is not an overseer (what the seal shows them is the audience's rule). Every Python reading is this one."""
    return user.is_active and not user.is_superuser and user.has_perm('.'.join(OVERSEE))


def oversees():
    """A subquery with a row when whoever is looking holds Oversee (`holders`)."""
    return holders().filter(pk=sealing.Viewing('user')).values('pk')


REACH_PARTS = (*sealing.PARTS, SHELL)


def reach(user):
    """What the change token needs of a signed-in `user` (core.sealing.Reach), in one statement over the experiments,
    from the seal's own definition of a grant (`_seen`): per part, the experiments whose part they may not read
    (hidden_work's rule: not open and not theirs; for the platform admin only the private ones), whether they hold
    Oversee, and a digest of what they read (each experiment they read some part of, with those parts). The
    digest names nothing they may not read, so a sealed experiment made, changed or ended elsewhere never moves it;
    a grant, a share's end, a team change or an audience change that opens or closes one to them does. A viewer with no
    id (`_person`) has every experiment of a barred audience hidden, for every part."""
    flags = {f'_{part}': ExpressionWrapper(_seen(user.pk, part), output_field=BooleanField()) for part in REACH_PARTS}
    rows = Experiment._base_manager.annotate(**flags).values_list('pk', 'audience', *flags).order_by('pk')
    # Oversee as `load` reads it (the platform admin is not an overseer: what the seal shows them is the audience's
    # rule), from the rights Django has already read for the request.
    oversee = holds_oversee(user)
    barring = barred_audiences(user.is_superuser)
    hidden, seen = {part: set() for part in REACH_PARTS}, ['oversee'] if oversee else []
    for pk, audience, *reads in rows:
        parts = []
        for part, read in zip(REACH_PARTS, reads):
            if audience in barring and not read:
                hidden[part].add(str(pk))
            else:
                parts.append(part)
        if parts:
            seen.append(f'{pk}:{",".join(parts)}')
    digest = hashlib.sha256(' '.join(seen).encode()).hexdigest()[:16] if seen else ''
    return sealing.Reach(hidden={part: frozenset(ids) for part, ids in hidden.items() if ids}, oversee=oversee,
                         digest=digest)


def load(user):
    """The viewer for a signed-in `user`, for Python's decisions (the experiment's pages, the read log): their live
    teams and shares, with the parts' closure; `oversee` from the role matrix; for the platform admin the
    private experiments they are not in (`barred`). The windows are read on the database's clock, as the seal's
    statement reads them (`live`)."""
    team = frozenset(_members(user.pk).values_list('experiment_id', flat=True))
    granted = {}
    for experiment_id, part in _shares(user.pk).values_list('experiment_id', 'part').distinct():
        for each in closure([part]):
            granted.setdefault(each, set()).add(experiment_id)
    granted = {part: frozenset(ids) for part, ids in granted.items()}
    barred = frozenset()
    if user.is_superuser:
        reached = team.union(*granted.values())
        barred = frozenset(Experiment._base_manager.filter(audience__in=barred_audiences(True))
                           .exclude(pk__in=list(reached)).values_list('pk', flat=True))
    return sealing.Viewer(user_id=user.pk, username=user.get_username(), is_super=user.is_superuser,
                          oversee=holds_oversee(user),
                          team=team, granted=granted, barred=barred)


def kept_out(experiment, model, users):
    """The `users` who do not see a record of `model` that lies in a cell of `experiment`: whether it has started or not, so
    it can be said before it starts. The rule is the one the activity log's stamps are read by (core.audit): the work is
    hidden from them for a part the record is sealed with, and they are no overseer reading a farm fact."""
    if experiment.audience not in barred_audiences(False):
        return []
    parts, shown_to_overseers = sealing.stamp_parts(model), sealing.stamp_shows_overseer(model)
    found = []
    for user in users:
        with sealing.as_viewer(user):
            reached = sealing.reach()
        if (not (reached.oversee and shown_to_overseers)
                and any(str(experiment.pk) in reached.hidden.get(part, ()) for part in parts)):
            found.append(user)
    return found


def _uuid(value):
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def note_reads(ids, route, part=''):
    """Writes the read log for the experiments `ids` the person looking has just been shown (a page, a list, the
    activity log, the database viewer, the admin): every one that is not open and not theirs: the platform admin's
    read as support, a grantee's as a view (review F8). The lead reads them on Who looked."""
    current = sealing.viewer()
    if current is None or not ids:
        return
    from core.models import AccessEvent
    ids = [value for value in ids if _uuid(value)]            # an activity log names records of every kind
    if not ids:
        return
    sealed = (Experiment._base_manager.filter(pk__in=list(ids), audience__in=barred_audiences(False))
              .exclude(pk__in=list(current.team)).values_list('pk', flat=True))
    for pk in sealed:
        kind = AccessEvent.Kind.SUPPORT if current.is_super and pk not in current.everything() else AccessEvent.Kind.VIEW
        sealing.log_access(kind, 'experiment', pk, part=part, route=route)


def keepers_of(places):
    """{(unit id, system id, moment): [the people who keep those fish]} for many places at once (the alarms' fallback
    when no recipient rule names anyone who may see an alarm; `moment` the alarm's opening): the live leads of the
    experiments whose cells hold the unit or system on that moment's day, read on each cell's own site's clock (the
    seal's one day rule, core.sealing.day_on with the cell's `zone`; review 4, R1: no site is read per alarm), and every
    holder of Oversee (a place of (None, None, None): the holders alone). Four statements whatever the number of
    places (review 4, L1): the cells, the leads, the holders, the people."""
    from zoneinfo import ZoneInfo
    places = list(dict.fromkeys(places))
    if not places:
        return {}
    with sealing.system('the alarms’ fallback'):
        units = {str(unit) for unit, _system, _moment in places if unit}
        systems = {str(system) for _unit, system, _moment in places if system}
        cells = list(SealedCell.objects.filter(Q(unit__in=units) | Q(system__in=systems))
                     .values_list('unit', 'system', 'from_on', 'until_on', 'work', 'zone'))
        works = {}
        for unit, system, moment in places:
            works[(unit, system, moment)] = {
                work for cell_unit, cell_system, first, last, work, zone in cells
                if moment is not None and first <= sealing.day_on(moment, ZoneInfo(zone)) <= last
                and ((unit and str(cell_unit) == str(unit)) or (system and str(cell_system) == str(system)))}
        every_work = set().union(*works.values())
        leads = {}
        for experiment, user in Member._base_manager.filter(live(), experiment__in=every_work,
                                                             role=Member.Role.LEAD).values_list('experiment', 'user'):
            leads.setdefault(experiment, set()).add(user)
        overseers = set(holders().values_list('pk', flat=True))
        wanted = overseers.union(*leads.values()) if leads else overseers
        people = {person.pk: person for person in get_user_model()._base_manager.filter(pk__in=wanted, is_active=True)}
    found = {}
    for place, its_works in works.items():
        ids = overseers.union(*(leads.get(work, set()) for work in its_works))
        found[place] = sorted((people[pk] for pk in ids if pk in people), key=lambda person: person.get_username())
    return found


ALL = frozenset(sealing.PARTS)


def parts_of(experiment, current=None):
    """The parts of `experiment` the viewer of the moment reads: all of them for whoever works on it (in_team); for a
    grantee those of their live shares, with what they bring."""
    current = sealing.viewer() if current is None else current
    if in_team(experiment, current):
        return ALL
    return frozenset(part for part in sealing.PARTS if experiment.pk in current.granted.get(part, ()))


def in_team(experiment, current=None):
    """Whether the viewer works on the experiment: its team now, the system, anyone on an open experiment, the platform
    admin on one that is not private (owner amendment C4). Who may change it, if their role may."""
    current = sealing.viewer() if current is None else current
    return (current is None or experiment.pk in current.team
            or experiment.audience not in barred_audiences(current.is_super))


def cells():
    """The sealed cells (the database view)."""
    return SealedCell.objects.all()


def lineage(ids):
    """{experiment id: the ids of the experiments it was copied from: its source, its source's source and on} (as text),
    for `ids`. A copy starts with its source's words, which may be those of the source's own source (EXP-5). One statement
    a generation; a source is never gone (`copied_from` is DO_NOTHING under a database constraint)."""
    found = {str(pk): set() for pk in ids}
    asked_for = {pk: {pk} for pk in found}
    while asked_for:
        rows = Experiment._base_manager.filter(pk__in=list(asked_for), copied_from__isnull=False)
        before, asked_for = asked_for, {}
        for pk, source in rows.values_list('pk', 'copied_from_id'):
            for copy in before[str(pk)]:
                if str(source) not in found[copy]:
                    found[copy].add(str(source))
                    asked_for.setdefault(str(source), set()).add(copy)
    return found


def named_from(model, works):
    """core.sealing's question: the parts of a copy's design, and the places named after them, have the names their source
    gave them."""
    from . import models as m
    if model not in (m.Factor, m.Level, m.ExperimentGroup, m.GroupLevel, m.Replicate, m.ReplicateUnit, m.ReplicateSystem):
        return {}
    return lineage(work for work in works if _uuid(work))


def _grant_tables():
    """The tables a write to which can change what someone reads (core.sealing.forget): the experiments (their
    audience), the team places, the shares, a person's roles and rights, a role's rights."""
    from django.contrib.auth.models import Group
    user = get_user_model()
    return tuple(model._meta.db_table for model in (
        Experiment, Member, ExperimentShare, user, user.groups.through, user.user_permissions.through,
        Group.permissions.through))


class Provider:
    load = staticmethod(load)
    cells = staticmethod(cells)
    hidden_work = staticmethod(hidden_work)
    oversees = staticmethod(oversees)
    reach = staticmethod(reach)
    note_reads = staticmethod(note_reads)
    keepers_of = staticmethod(keepers_of)
    holders = staticmethod(holders)
    named_from = staticmethod(named_from)


def register():
    """What a sealed cell is and who is granted what, from this app's ready."""
    Provider.grant_tables = _grant_tables()
    sealing.register_provider(Provider)


def declare_all():
    """The seals of the experiments' own records: the experiment itself is shown to anyone granted any part of it; its
    design (factors, levels, groups, replicates) with the design; its placements and bookings with the systems; its team
    and shares with the shell (the lead's page says who may read it)."""
    from . import models as m
    # Its own log entries hold its design (the factors, the hypothesis, the allocation) and its places (the tanks): shown
    # to whoever reads both (review L6), never on the shell alone.
    sealing.declare(m.Experiment, part=SHELL, cls=sealing.SCIENCE, work='', log_parts=('design', 'systems'))
    for model, path in ((m.Factor, 'experiment'), (m.Level, 'factor__experiment'), (m.ExperimentGroup, 'experiment'),
                        (m.GroupLevel, 'experiment'), (m.Replicate, 'group__experiment')):
        sealing.declare(model, part='design', cls=sealing.SCIENCE, work=path)
    for model in (m.ReplicateUnit, m.ReplicateSystem):
        sealing.declare(model, part='systems', cls=sealing.SCIENCE, work='replicate__group__experiment')
    for model in (m.Member, m.ExperimentShare):
        sealing.declare(model, part=SHELL, cls=sealing.SCIENCE, work='experiment')
    sealing.declare(m.SealedCell, mode=sealing.EXEMPT,
                    reason='The sealed cells themselves: read by the seal alone, never by a page.')
