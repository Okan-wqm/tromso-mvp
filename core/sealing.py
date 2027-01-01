"""Confidential cells, the framework: who is looking (the viewer), the registry of sealed models, and the one predicate
made from it that every sealed model's managers apply.

A cell is a unit or a system booked to a confidential piece of work for a range of days (experiments: a sealed
experiment's placements and system bookings). A record on a cell, dated inside it, does not exist for someone the work's
owner has not granted: no page, list, count, export, choice or search shows it. This module knows nothing of experiments:
the provider that knows what a cell is and who is granted registers itself (experiments/sealing.py, `register_provider`),
and each app declares how its models are sealed (`declare_all` in its module `sealing`, called before anything reads one:
`declare_every_app`).

The rule is applied in one place, the managers: a model declared with a filtering seal gets `SealedMixin` on its managers
(`objects` and `all_objects`), so every read through them is narrowed for the viewer of the moment. Django's base manager,
which following a link to one record uses (`movement.unit`), is not narrowed: a visible row never points at a sealed
record because a leaf is sealed by the same cell as its master (the tests prove it per link).

Fail closed: a read of a sealed model with no viewer and no `system(...)` raises `NoViewer`, and a person's Reach asked
of a provider that reads none raises `NoReach`. A request gets its viewer
from `SealingMiddleware`; management commands (but runserver) and the test runner read as the system (`enter_process_system`);
a few named reads that must count everything (a legal figure, a fold, the delete plan, the booking check) run inside
`system(reason)`, and a test names every such call site."""
import contextvars
import functools
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from contextlib import contextmanager
from dataclasses import dataclass, field

from django.core import checks
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Case, Exists, ExpressionWrapper, F, Func, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Cast, Coalesce
from django.db.models.lookups import IsNull, LessThanOrEqual
from django.db.models.sql.datastructures import BaseTable

from .ranges import DateRange, DaysTogether


# The parts of a confidential piece of work a grant can open (experiments: the owner's five).
PARTS = ('design', 'results', 'systems', 'data', 'water')
# A seal's class: a farm fact (the fish, their feed, water, health; an `oversee` holder sees it) or science (the design
# and the results; only the team and the grantees).
FACT, SCIENCE = 'fact', 'science'
# A seal's mode: `row` filters the model's rows; `exempt` leaves them, with a written reason.
ROW, EXEMPT, ABOUT = 'row', 'exempt', 'about'
# The records a cell reaches. A model with a link to one of these, directly or through other models, must declare its seal.
KEYED = ('farm.Tank', 'farm.System', 'farm.Batch', 'farm.SamplingPoint', 'farm.Equipment', 'farm.StockOperation',
         'farm.HealthEvent', 'sensors.Binding', 'sensors.Channel', 'tasks.Task', 'reports.Report',
         'experiments.Experiment')


class NoViewer(RuntimeError):
    """A sealed model was read with nobody looking: no request's viewer, no `as_viewer`, no `system(...)`."""


class NotDeclared(RuntimeError):
    """A model that reaches a unit, a system or another keyed record was read through its managers before its seal was
    declared: the queryset would carry none for as long as it is kept (a form's choices are made once)."""


class NoReach(RuntimeError):
    """A person's Reach (`reach`, `reach_key`) was asked of a provider that reads none: refused, never "nothing hidden"."""


@dataclass(frozen=True)
class Viewer:
    """Who is looking and what they are granted: the ids of the pieces of work they are in the team of (every part) and,
    per part, those they hold a live grant of. `oversee`: they see the farm facts of every cell (the role matrix's
    Oversee). A superuser (the platform admin) sees everything but `barred`: the work whose owner keeps it from the
    platform admin too (owner amendment C4); each read of science they are not granted is logged, `support`."""
    user_id: int | None = None
    username: str = ''
    is_super: bool = False
    oversee: bool = False
    team: frozenset = frozenset()
    granted: dict = field(default_factory=dict)
    barred: frozenset = frozenset()

    def sees(self, part):
        """The ids of the pieces of work whose `part` this viewer may read."""
        return self.team | self.granted.get(part, frozenset())

    @property
    def any_grant(self):
        """The viewer reads some confidential work (their pages are not to be cached)."""
        return bool(self.team) or any(self.granted.values())

    def everything(self):
        """The ids of every piece of work this viewer reads some part of."""
        return self.team.union(*self.granted.values())


NOBODY = Viewer()


@dataclass(frozen=True)
class Who:
    """Who is looking, known without a query: what the seal's predicate needs (the person's id and whether they are the
    platform admin). What they are granted is read inside the same SQL statement as the rows (the provider's
    subqueries), so narrowing a read costs no query of its own; the full Viewer is loaded only where Python decides
    (an experiment's own pages, the read log)."""
    user_id: int | None = None
    username: str = ''
    is_super: bool = False


def who_of(user):
    if user is None or not user.is_authenticated:
        return Who()
    return Who(user_id=user.pk, username=user.get_username(), is_super=user.is_superuser)


class _System:
    """Reading as the system: every row, for a named reason."""

    def __init__(self, reason):
        self.reason = reason


class _Lazy:
    """A request's viewer: who it is (no query), and what they are granted, loaded when Python first asks (`viewer()`)
    and kept for the rest of the request. `read` says that a sealed model was read for them."""

    def __init__(self, user):
        self.user = user
        self.light = None
        self.read = False
        self.memo = {}

    def get(self):
        return memo(('viewer',), lambda: load(self.user))

    def who(self):
        if self.light is None:
            self.light = who_of(self.user)
        self.read = True
        return self.light


_current = contextvars.ContextVar('sealing_current', default=None)
_process_reason = None


def process_reason(argv):
    """Why a process started with `argv` reads as the system: a management command but runserver (whose requests each
    have their viewer); None for runserver or no command."""
    if len(argv) < 2 or argv[1] == 'runserver':
        return None
    return f'command {argv[1]}'


def enter_process_system(reason):
    """The whole process reads as the system unless a viewer is set (manage.py's commands but runserver, the test
    runner)."""
    global _process_reason
    _process_reason = reason


def leave_process_system():
    global _process_reason
    _process_reason = None


@contextmanager
def system(reason):
    """Reads inside this block see every row: for a figure that must count everything (a legal report, a fold whose
    total a partial read would make wrong), the delete plan and the booking check. Every call site is named in
    core/tests_sealing.py."""
    token = _current.set(_System(reason))
    try:
        yield
    finally:
        _current.reset(token)


def reads_as_system(reason):
    """A decorator: the function, or every method of the class, reads as the system for `reason`. For the computation
    of a fact that must count every unit whoever asks (the medicine withdrawal's reader: fish held by a course in a
    sealed tank are held wherever they went), never for what is printed: what a page shows of the fact is read as its
    person. Each use is named among the system's readers (core/tests_sealing.py)."""
    import functools
    import inspect

    def wrapped(function):
        @functools.wraps(function)
        def inner(*args, **kwargs):
            with system(reason):
                return function(*args, **kwargs)
        return inner

    def decorate(target):
        if inspect.isfunction(target):
            return wrapped(target)
        for attribute, member in list(vars(target).items()):
            if inspect.isfunction(member):
                setattr(target, attribute, wrapped(member))
            elif isinstance(member, (staticmethod, classmethod)):
                setattr(target, attribute, type(member)(wrapped(member.__func__)))
            elif isinstance(member, property):
                setattr(target, attribute, property(*(wrapped(part) if part else None
                                                    for part in (member.fget, member.fset, member.fdel))))
        return target
    return decorate


@contextmanager
def as_viewer(user):
    """Reads inside this block are narrowed for `user` (a request does this in SealingMiddleware)."""
    token = _current.set(_Lazy(user))
    try:
        yield
    finally:
        _current.reset(token)


@contextmanager
def as_nobody():
    """Reads inside this block as a viewer nobody has granted anything (an anonymous visitor, `_reach_of_nobody`): every
    piece of confidential work hidden, Oversee too. What anybody may read: the words a stored text keeps for a reader
    who may not read what its writer read (core.audit.sealed)."""
    from django.contrib.auth.models import AnonymousUser
    with as_viewer(AnonymousUser()):
        yield


# ---- the records words name (core.audit.sealed: words stored now, read later by whoever opens the log) ------------
_naming = contextvars.ContextVar('sealing_naming', default=None)


@contextmanager
def naming():
    """Collects the records of sealed models that the words built inside the block name (`name`): {(model label, field):
    set of values}. Words stored to be read later by others (the activity log's warnings gone past, core.audit.sealed)
    are judged when they are read by the records they named, so whatever builds such words through the seal (a unit's
    code said through its sealed manager, a course's words through `hidden_among` of the course) names the records here
    as it goes, whoever is looking (the system too: its words name everything)."""
    found = {}
    token = _naming.set(found)
    try:
        yield found
    finally:
        _naming.reset(token)


def name(model, values, field='pk'):
    """Notes that the words being built name the rows of `model` whose `field` holds one of `values` (a code said, a
    record's words); nothing when no `naming` block is open."""
    found = _naming.get()
    if found is not None:
        found.setdefault((model._meta.label, field), set()).update(str(value) for value in values
                                                                   if value not in (None, ''))


_hearing = contextvars.ContextVar('sealing_hearing', default=None)


@contextmanager
def hearing(heard):
    """Calls `heard(record, words)` for every record of a sealed model that says its name (`str`) inside the block: how the
    activity log knows which sealed records the words it stores name (core.audit.source_language)."""
    token = _hearing.set(heard)
    try:
        yield
    finally:
        _hearing.reset(token)


def _heard_by_name(model):
    """Has the records of `model` heard when they say their name (`hearing`)."""
    say = model.__str__
    if getattr(say, 'heard', False):
        return

    @functools.wraps(say)
    def said(self):
        words = say(self)
        heard = _hearing.get()
        if heard is not None:
            heard(self, words)
        return words
    said.heard = True
    model.__str__ = said


def capture():
    """The current reading context, to carry into a generator that runs after the request (a streamed export)."""
    return _current.get()


@contextmanager
def restore(captured):
    token = _current.set(captured)
    try:
        yield
    finally:
        _current.reset(token)


def is_person(captured):
    """Whether a captured reading context (`capture`) is a person's (a request's or `as_viewer`'s), not the system's or
    nobody's: the delete plan counts its blockers as that person (core.softdelete.held)."""
    return isinstance(captured, _Lazy)


def viewer():
    """The viewer of the moment; None when reading as the system. Raises NoViewer when nobody is looking."""
    current = _current.get()
    if isinstance(current, _Lazy):
        return current.get()
    if isinstance(current, _System):
        return None
    if _process_reason is not None:
        return None
    raise NoViewer('A sealed model was read outside a request, `as_viewer` or `system(...)`.')


def who():
    """Who is looking, for the seal's predicate (no query); None when reading as the system. Raises NoViewer when nobody
    is looking."""
    current = _current.get()
    if isinstance(current, _Lazy):
        return current.who()
    if isinstance(current, _System):
        return None
    if _process_reason is not None:
        return None
    raise NoViewer('A sealed model was read outside a request, `as_viewer` or `system(...)`.')


class Viewing(models.Expression):
    """Who is looking, read when the SQL is compiled, never when the queryset is built (review F1): a queryset made at
    import or at class level (a form's choices) carries the seal, and each evaluation reads its own request's person.
    `looking`: someone is looking (false for the system); `super`: the platform admin; `user`: the person's id (NULL for
    an anonymous visitor). With nobody looking, compiling raises NoViewer: the read fails, it never shows everything."""

    contains_aggregate = False

    def __init__(self, what):
        super().__init__(output_field=models.IntegerField() if what == 'user' else models.BooleanField())
        self.what = what

    def __repr__(self):
        return f'Viewing({self.what!r})'

    def get_group_by_cols(self):
        return []

    def as_sql(self, compiler, connection):
        current = who()
        if self.what == 'user':
            return '%s', [None if current is None else current.user_id]
        flag = current is not None if self.what == 'looking' else (current is not None and current.is_super)
        return ('TRUE' if flag else 'FALSE'), []


class Sealed(models.ExpressionWrapper):
    """The seal's condition, decided when the SQL is compiled, never when the queryset is built (review F1), from the
    person's Reach (read once per request, `reach()`): FALSE for the system (a command, a named system read) and for a
    person from whom nothing is hidden, FALSE for a farm fact (`fact`) when they hold Oversee; the condition itself
    otherwise, with the hidden work's ids written in (HiddenWork). Its subqueries are compiled only then, so a read
    costs what an unsealed one does wherever no confidential work is hidden from the person (the farm's every day)."""

    def __init__(self, condition, fact=False):
        super().__init__(condition, output_field=models.BooleanField())
        self.fact = fact

    def as_sql(self, compiler, connection):
        if who() is None:
            return 'FALSE', []
        found = _reach_of_person()
        if found is not None and (not any(found.hidden.values()) or (self.fact and found.oversee)):
            return 'FALSE', []
        return super().as_sql(compiler, connection)


class HiddenWork(models.Expression):
    """The ids of the work whose `part` the person looking may not read, as the right-hand side of an `__in`: written in
    from their Reach when the SQL is compiled (literal ids; an empty set when none), or, with no Reach to read (a
    provider without one), the provider's own subquery, read in the statement."""

    contains_aggregate = False

    def __init__(self, part, subquery):
        super().__init__(output_field=subquery.model._meta.pk)
        self.part, self.subquery = part, subquery

    def __repr__(self):
        return f'HiddenWork({self.part!r})'

    def get_group_by_cols(self):
        return []

    def as_sql(self, compiler, connection):
        found = _reach_of_person()
        if found is None:
            sql, params = self.subquery.query.get_compiler(connection=connection).as_sql()
            return f'({sql})', params
        key = self.output_field
        ids = sorted(found.hidden.get(self.part, ()))
        if not ids:
            return f'(SELECT NULL::{key.db_type(connection)} WHERE FALSE)', []
        return '(' + ', '.join(['%s'] * len(ids)) + ')', [key.get_db_prep_value(key.to_python(each), connection)
                                                          for each in ids]


def _reach_of_person():
    """The Reach of the person looking, or None when the provider reads none (the condition is then compiled whole)."""
    if _provider is None or not hasattr(_provider, 'reach'):
        return None
    return _reach()


@dataclass(frozen=True)
class Reach:
    """What the change token needs of the person looking (core.audit.revision, monitoring's change_token), read in one
    statement: `hidden`, per part, the ids of the work whose part they may not read; `oversee`, they hold Oversee;
    `digest`, a short text that changes when what they read changes (a grant, a share's end, a team, an audience) and
    names nothing they may not read ('' when they read no confidential work)."""
    hidden: dict = field(default_factory=dict)
    oversee: bool = False
    digest: str = ''


SEES_ALL = Reach()


def reach():
    """The Reach of the person looking, once per request (`memo`); SEES_ALL for the system, which hides nothing; for a
    person, NoReach when the provider reads none (never "nothing hidden"). The seal reads the same one (`_reach`), so
    the change token's read of it costs no statement of its own."""
    return _reach()


def _reach():
    current = _current.get()
    if isinstance(current, _Lazy):
        # Reading what the person may read is reading the seal: the answer is made for them alone (no-store), whether
        # something turns out hidden or not, so its headers never tell which (run 45704864961).
        current.who()
    elif who() is None:
        return SEES_ALL
    if _provider is None:
        return SEES_ALL
    if current.who().user_id is None:
        return memo(('reach',), _reach_of_nobody)
    if not hasattr(_provider, 'reach'):
        # The seal's own reads compile their condition whole without one (`_reach_of_person`); a reader of the Reach
        # (a cache key, the change token, the activity log's and the versions' rule) would take "nothing hidden" and
        # show everything (REVIEW-6 F6-9).
        raise NoReach('A person\'s Reach was asked of a provider that reads none.')
    return memo(('reach',), lambda: _provider.reach(current.user))


def _reach_of_nobody():
    """The Reach of a viewer with no id (an anonymous visitor; `as_viewer(AnonymousUser())`, as the alarm router reads
    which alarms lie on a sealed cell): no grant and no Oversee, so per part the work hidden from them is the provider's
    own statement of it (`hidden_work`) read with the id a bound NULL (`Viewing('user')`), which equals no grant. One
    statement, as a person's Reach is; never the provider's Reach of a person, so the seal never takes an id-less
    viewer's grants as matches whatever a provider would answer for one (REVIEW-6 F6-1: the provider's read every live
    share as theirs)."""
    seals = _registry.values()
    parts = sorted(set(PARTS) | {seal.part for seal in seals} | {part for seal in seals for part in seal.log_parts})
    flags = {f'_{index}': ExpressionWrapper(Q(pk__in=_provider.hidden_work(part)), output_field=models.BooleanField())
             for index, part in enumerate(parts)}
    hidden = {part: set() for part in parts}
    for pk, *hides in unsealed(_provider.hidden_work(parts[0]).model).annotate(**flags).values_list('pk', *flags):
        for part, hid in zip(parts, hides):
            if hid:
                hidden[part].add(str(pk))
    return Reach(hidden={part: frozenset(ids) for part, ids in hidden.items() if ids})


def reach_key():
    """A short name for what the person looking may read of the sealed records: '' when nothing is hidden from them
    (the system's reading, and every person's on a farm with no confidential work), else a digest of the work hidden
    from them per part and of Oversee. Two people with the same key read the same rows of every sealed model, so a value
    computed from sealed records may be kept for one key and served to the other (review L3); never across keys."""
    import hashlib
    found = reach()
    if not any(found.hidden.values()):
        return ''
    text = ';'.join(f'{part}:{",".join(sorted(ids))}' for part, ids in sorted(found.hidden.items()) if ids)
    return hashlib.sha256(f'{text}|{found.oversee}'.encode()).hexdigest()[:16]


def forget():
    """What has been read of the person looking (their Reach, their Viewer, the memo) is read again on the next ask:
    called after any statement that writes a table that says who reads what (the provider's `grant_tables`, seen by the
    connections' execute wrapper whatever wrote it: a save, a queryset update, a bulk create, SQL of its own), so a read
    after it in the same request or `as_viewer` block is narrowed by what holds now. It forgets for every reading in the
    process, not only the one of the moment: a grant written inside `system(...)` or a `reads_as_system` function is
    seen by the request around it too (landing review S1)."""
    global _generation
    _generation += 1
    current = _current.get()
    if isinstance(current, _Lazy):
        current.memo.clear()


# How many times a grant has been written in this process (`forget`): a value kept before the last one is read again.
_generation = 0


def _kept_while():
    """When a value read now may be used again: until the next grant write (`_generation`), and, when read inside a
    transaction block, only while that block is open (the savepoints open now): a block rolled back may have written a
    grant the value saw, and Django says nothing of a rollback (landing review S2). One read outside a block holds until
    the next grant write."""
    from django.db import connection
    return _generation, tuple(connection.savepoint_ids) if connection.in_atomic_block else None


def _still_good(kept):
    from django.db import connection
    generation, block = kept
    if generation != _generation:
        return False
    if block is None:
        return True
    return connection.in_atomic_block and tuple(connection.savepoint_ids[:len(block)]) == block


def this_minute():
    """The minute it is: part of the key of a condition kept for a request (`memo`), since a cell's today is written into it when
    it is built (`_today`) and the day changes on a minute in every time zone."""
    from django.utils import timezone
    return timezone.now().replace(second=0, microsecond=0)


def memo(key, compute):
    """`compute()`, kept for the rest of the request (or `as_viewer` block) under `key`: for a page that asks the
    same question of the seal for many rows (which unit codes the person may see), once."""
    current = _current.get()
    if not isinstance(current, _Lazy):
        return compute()
    kept = current.memo.get(key)
    if kept is None or not _still_good(kept[1]):
        when = _kept_while()
        kept = current.memo[key] = (compute(), when)
    return kept[0]


def system_reason():
    """Why the system is reading now ('' when someone is looking)."""
    current = _current.get()
    if isinstance(current, _System):
        return current.reason
    if current is None and _process_reason is not None:
        return _process_reason
    return ''


# ---- the provider -----------------------------------------------------------------------------------------------
_provider = None


def register_provider(provider):
    """The app that knows what a cell is (experiments) gives: `load(user) -> Viewer` (for Python's decisions),
    `cells()` (a queryset of the sealed cells: unit, system, from_on, until_on, work id), `hidden_work(part)` (a
    queryset of the ids of the work whoever is looking may not read for that part, built with Viewing so it is read
    when the statement runs) and `oversees()` (a queryset that has a row when whoever is looking holds Oversee)."""
    global _provider, _grant_tables
    _provider = provider
    _grant_tables = tuple(f'"{table}"' for table in getattr(provider, 'grant_tables', ()))
    from django.db import connections
    from django.db.backends.signals import connection_created
    connection_created.connect(_watch_grant_writes, dispatch_uid='core.sealing.watch_grant_writes')
    for connection in connections.all(initialized_only=True):
        _watch_grant_writes(connection=connection)


_grant_tables = ()
_WRITES = ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')


def _forget_after_grant_writes(execute, sql, params, many, context):
    """An execute wrapper: after a statement that writes one of the grant tables, `forget()`."""
    try:
        return execute(sql, params, many, context)
    finally:
        if (_grant_tables and isinstance(sql, str) and sql.lstrip()[:8].upper().startswith(_WRITES)
                and any(table in sql for table in _grant_tables)):
            forget()


def _watch_grant_writes(sender=None, connection=None, **kwargs):
    if _forget_after_grant_writes not in connection.execute_wrappers:
        connection.execute_wrappers.append(_forget_after_grant_writes)


def provider():
    return _provider


def work_ids(queryset):
    """The ids of the confidential work the rows of `queryset` belong to (a model sealed with `work`: the experiments
    and their own records), or [] for any other model."""
    seal = seal_of(queryset.model)
    if seal is None or seal.work is None:
        return []
    path = f'{seal.work}__pk' if seal.work else 'pk'
    return list(queryset.order_by().values_list(path, flat=True).distinct())


def named_from(model, works):
    """{work id: the ids of the other works from which a record of `model` in it may have its name} (ids as text; the
    provider's `named_from`): a copied experiment's groups and factors carry the names its source gave them, and the
    activity log keeps a record's name as plain text (core.audit.stamp). A work with none may be left out."""
    if not works or not hasattr(_provider, 'named_from'):
        return {}
    return _provider.named_from(model, works)


def note_reads(ids, route, part=''):
    """The read log of confidential work the person looking has just been shown (the provider's note_reads), from a
    place that knows only record ids: the activity log, the database viewer."""
    if _provider is not None and hasattr(_provider, 'note_reads'):
        _provider.note_reads(ids, route, part)


def load(user):
    """The viewer for `user`: nobody for an anonymous visitor."""
    if user is None or not user.is_authenticated:
        return NOBODY
    if _provider is None:
        return Viewer(user_id=user.pk, username=user.get_username(), is_super=user.is_superuser)
    return _provider.load(user)


# ---- the registry -----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Seal:
    """How one model is sealed.

    - `unit`, `system`: the path from the model to the unit (a Tank) or the system its row lies on ('pk' for the unit or
      system itself; a many-to-many link such as a treatment's units is allowed);
    - `day`: the path to the row's day (a date or a moment), or two paths (first, last) for a row that spans days; none
      for a master record (a unit, a system), sealed while today is inside a cell;
    - `standing`: a row of two days (or of two moments, the second not held: a probe's binding) that is a standing fact of
      its place, not a record of those days (the feeding table assigned to a unit, its temperature profile, the probe in
      it): a cell its days meet does not hide it whole (EXP-LATE-1: a trial without
      a diet took the farm's own open-ended table from the people who feed the tank on every other day). It is hidden
      while today is inside a cell it meets, as its unit is, and when no day of it is outside the cells (a trial's own
      diet, booked ahead too); else it is read, and a day of it that has come inside a cell is withheld (`withheld_days`).
      A day ahead is never withheld nor refused: that would tell a booking, day by day, to whoever tries;
    - `work`: the path to the confidential work's id, for the work's own records (an experiment's factors); '' for the
      work itself;
    - `via`: the links to parent rows the row is sealed with (an escape record with its stock operation): it is hidden
      when the parent named is hidden;
    - `any_of`: (model label, link) of child rows: the row is shown when one of its children is (a batch is shown while
      one of its movements is), and hidden when it has children and none is shown;
    - `there`: (with `any_of`) a function of the part that says, as an expression on OuterRef('pk'), whether the row stands in
      the open today though every child of it is hidden: it is then shown. A batch stocked inside a trial whose fish are in a
      tank the trial has left: fish nobody is told of are fed twice, or not at all, or harvested inside a withdrawal;
    - `made_by`: (with `any_of`) the condition on the child the row was made with (a batch's stocking). While that one is
      hidden, what it fixed on the row (its day, the words written then) is a record of that child's moment: the pages withhold
      it (`made_unseen`), and a copy of the row as it is stored leaves the row out;
    - `hidden_with`: (model label, link) of child rows: the row is hidden while one of its children is (a store's
      operation with a draw for a sealed course);
    - `held_by`: (model label, link) of standing child rows that hold the row one at a time (a sensor channel's bindings): it
      is hidden while the one that holds it now is, and when none of them is shown (a trial's own probe); a row with none is
      shown. What it measured in between is withheld by its moments (sensors/withheld.py);
    - `lay`: (model label, link, the row's own link, the row's moment) of a row whose place is where a row of that model
      with the same link was at its moment (a channel's calibration: the binding that held then): sealed by that place
      and moment, whatever became of its parents since;
    - `mode`: ROW filters the rows; EXEMPT does not, and `reason` says why; ABOUT is a row that names another record by
      its entity type and id (the activity log, the read log, the form keys): it is hidden when the record it names is,
      by `rows(queryset)` (core.audit.sealed_out), wherever it is read through narrow (the database viewer)."""
    model: type
    part: str = 'data'
    cls: str = FACT
    unit: object = ''
    system: object = ''
    day: object = None
    work: str | None = None
    via: tuple = ()
    any_of: tuple = ()
    there: object = None
    made_by: object = None
    hidden_with: tuple = ()
    held_by: tuple = ()
    lay: tuple = ()
    mode: str = ROW
    reason: str = ''
    rows: object = None
    # The parts the activity log's entries about a record of the model may hold beyond `part` (an experiment's entries
    # hold its design and its places, review L6): such an entry is shown only to whoever reads every one of them.
    log_parts: tuple = ()
    standing: bool = False

    @property
    def filters(self):
        return self.mode == ROW


_registry = {}


def declare_every_app():
    """Declares every app's seals (its module `sealing`, `declare_all`), first of all in core's ready: a form's choices are
    made when its module is imported, which an app's ready may do for any other (its tabs, its dialogs), and a queryset made
    before its model's seal was declared carries none (SEC-5; `narrow` refuses it)."""
    from importlib import import_module

    from django.apps import apps
    from django.utils.module_loading import module_has_submodule
    for config in apps.get_app_configs():
        if config.name != 'core' and module_has_submodule(config.module, 'sealing'):
            import_module(f'{config.name}.sealing').declare_all()


def declare(model, **options):
    """Declares how `model` is sealed (from its app's `declare_all`)."""
    seal = Seal(model, **options)
    if seal.mode == ROW and not (seal.unit or seal.system or seal.work is not None or seal.via or seal.any_of
                                 or seal.hidden_with or seal.held_by or seal.lay):
        raise ValueError(f'{model._meta.label}: a filtering seal names a unit, a system, a work, a parent or children.')
    if seal.standing and (not isinstance(seal.day, tuple) or not (seal.unit or seal.system) or any(
            model._meta.get_field(path.split('__')[0]).many_to_many for path in (*_paths(seal.unit), *_paths(seal.system)))):
        raise ValueError(f'{model._meta.label}: a standing row has a place of its own and two days.')
    if seal.mode == ABOUT and seal.rows is None:
        raise ValueError(f'{model._meta.label}: a row about other records says how it is narrowed.')
    if seal.mode == EXEMPT and not seal.reason:
        raise ValueError(f'{model._meta.label}: an exempt model says why.')
    _registry[model._meta.label] = seal
    if seal.filters:
        _heard_by_name(model)
    _depths.clear()
    for asked in (places_of, linked_by, sealed_with):
        asked.cache_clear()
    return seal


def registry():
    return list(_registry.values())


def seal_of(model):
    return _registry.get(model._meta.concrete_model._meta.label)


def _links(model):
    for item in model._meta.get_fields():
        if (item.many_to_one or item.many_to_many or item.one_to_one) and item.concrete and item.related_model:
            yield item.related_model


def reaches_keyed(model, keyed=KEYED):
    """Whether `model` is keyed or links to a keyed record, directly or through other models."""
    seen, frontier = set(), [model]
    while frontier:
        current = frontier.pop()
        label = current._meta.label
        if label in seen:
            continue
        seen.add(label)
        if label in keyed:
            return True
        frontier.extend(related for related in _links(current) if related._meta.label not in seen)
    return False


@functools.cache
def _needs_a_seal(model):
    """Whether `model` must declare a seal (`undeclared`'s question of one model, asked by every read of one without)."""
    return not model._meta.abstract and not model._meta.proxy and reaches_keyed(model)


def undeclared(model_list):
    """The labels of the models that reach a keyed record and declare no seal."""
    return [model._meta.label for model in model_list
            if _needs_a_seal(model) and seal_of(model) is None]


@checks.register()
def check_registry(app_configs=None, models=None, **kwargs):
    """E101: a model reaching a unit, a system or another keyed record without a seal. E102: a filtering seal whose
    model has a manager without SealedMixin."""
    from django.apps import apps
    # Many-to-many tables Django makes on its own count too (a treatment's units: review T4, L8).
    model_list = models if models is not None else apps.get_models(include_auto_created=True)
    errors = [checks.Error(f'{label} reaches a unit, a system or another sealed record and declares no seal.',
                           hint='Declare it with core.sealing.declare(...) in its app\'s sealing.py, or exempt it with a '
                                'reason.', id='core.E101')
              for label in undeclared(model_list)]
    for seal in registry():
        # A many-to-many table Django makes is read through its two ends' sealed managers, or narrowed (the database
        # viewer, `narrow`): it has no manager of its own to seal.
        if seal.filters and not seal.model._meta.auto_created:
            for manager in seal.model._meta.managers:
                if not isinstance(manager, SealedMixin):
                    errors.append(checks.Error(f'{seal.model._meta.label}.{manager.name} reads past the seal.',
                                               hint='Give the manager core.sealing.SealedMixin.', id='core.E102'))
    return errors


# ---- the predicate ----------------------------------------------------------------------------------------------
def _field_path(model, path):
    """The fields a path walks ('point__unit' on a water sample: point, unit)."""
    found, current = [], model
    for name in path.split('__'):
        item = current._meta.get_field(name)
        found.append(item)
        current = item.related_model
    return found


def _correlated(model, path, target):
    """(inner lookup from a cell's `target` (unit or system), outer reference) so that a cell row matches the outer
    row's record at `path` with no join added to the outer query: 'unit' -> ('unit', OuterRef('unit')); 'point__unit'
    on a water sample -> ('unit__<points>', OuterRef('point')); 'units' (many-to-many) -> ('unit__<treatments>',
    OuterRef('pk'))."""
    if path == 'pk':
        return target, OuterRef('pk')
    fields = _field_path(model, path)
    first = fields[0]
    rest = fields[1:] if not first.many_to_many else fields
    inner = [target] + [item.related_query_name() for item in reversed(rest)]
    lookup = '__'.join(inner)
    return lookup, OuterRef(first.name if not first.many_to_many else 'pk')


def _day_filter(model, day):
    """The conditions on a cell's days for the outer row's `day`."""
    if day is None:
        today = _today()
        return Q(from_on__lte=today, until_on__gte=today)
    if isinstance(day, tuple):
        # A row that spans days (a binding, a treatment, a recurring task) meets a cell when the two overlap; an empty
        # end is open (it runs on), an empty start has always been.
        first, last = day
        first_day = Coalesce(_day_ref(model, first), Value(date.min), output_field=models.DateField())
        last_day = Coalesce(_day_ref(model, last), Value(date.max), output_field=models.DateField())
        return Q(until_on__gte=first_day, from_on__lte=last_day)
    # A row without its day (a task with no due date) lies on the cell while the cell is current.
    ref = Coalesce(_day_ref(model, day), _today(), output_field=models.DateField())
    return Q(from_on__lte=ref, until_on__gte=ref)


def _cell_day(moment):
    """THE seal's day rule in SQL (landing review 3, S4): a moment's day on the clock of the cell it is compared with,
    the cell's site's (`zone`, a column of the provider's cells), never the company's: a cell's days are its site's.
    `day_on` is the same rule in Python."""
    return Cast(Func(F('zone'), moment, function='timezone', output_field=models.DateTimeField()), models.DateField())


def day_on(moment, zone):
    """THE seal's day rule in Python: `moment`'s day on the clock of `zone` (a cell's site's): the day an alarm opened
    (experiments.sealing.keepers_of), the day a raw-data row is dated (experiments/rawdata.py). `_cell_day` is the same
    rule in SQL."""
    from django.utils import timezone
    return timezone.localtime(moment, zone).date()


def cell_today(zone):
    """THE today of a cell: today on the clock of `zone` (a cell's site's; a time zone or its name), read on the code's
    clock. The one source of "today" for the seal's cell day (`_today`: the same moment written into its statement) and
    for the code that ends, replaces, starts, seals or shows a cell (experiments.sealing.today; a guard holds the cells'
    modules to it, experiments.tests.test_one_clock). The seal read it on the database's clock (`Now()` in its
    statement) and the release rule on the code's, so with the two a midnight apart a tank released yesterday was
    still hidden as in its cell (the coordinator, 2026-12-07). The code's clock, because every day a cell's service
    writes is judged on it too (a release ends the diet's farm assignment, whose rule reads it:
    farm.feeding.assignments.end; every daily record's date, farm.stock.dates) and the tests hold it (a database's
    clock cannot be held). A share's and a team place's window are moments the database writes and reads
    (experiments.sealing.live), each on one clock."""
    from zoneinfo import ZoneInfo

    from django.utils import timezone
    return day_on(timezone.now(), ZoneInfo(zone) if isinstance(zone, str) else zone)


def _today():
    """Today on the cell's site's clock (`cell_today`'s moment), written into the statement when it is compiled, that is
    when the query runs: a queryset built earlier never keeps an old day."""
    from django.utils import timezone
    return _cell_day(Value(timezone.now(), output_field=models.DateTimeField()))


def _day_ref(model, path):
    target = _field_path(model, path)[-1]
    ref = OuterRef(path)
    if isinstance(target, models.DateTimeField):
        # The moment's day on the cell's site's clock; the outer reference is given its type, which a reference to the
        # outer query does not carry.
        return _cell_day(ExpressionWrapper(ref, output_field=models.DateTimeField()))
    return ExpressionWrapper(ref, output_field=models.DateField())


def _one_of(name, found):
    """Whether the column `name` is one of the values `found` gives, read once a statement (`= ANY(ARRAY(…))`, not `IN (…)`,
    which the database may ask again for every row, and for which it does not look the rows up by their index). Never of
    an empty column, whose answer is neither yes nor no: its caller says so."""
    from django.contrib.postgres.expressions import ArraySubquery
    return Func(F(name), ArraySubquery(found), template='(%(expressions)s))', arg_joiner=' = ANY(',
                output_field=models.BooleanField())


def _paths(value):
    return (value,) if isinstance(value, str) and value else tuple(value or ())


def _last_held(model, path):
    """The last day a standing row holds: its second day, or, of a moment (not held itself), the day of the one before."""
    if not isinstance(_field_path(model, path)[-1], models.DateTimeField):
        return _day_ref(model, path)
    return _cell_day(ExpressionWrapper(OuterRef(path) - Value(timedelta(microseconds=1)), output_field=models.DateTimeField()))


def _standing(seal, here, lookup, said=False):
    """THE rule of a standing row (Seal.standing), as two queries of the cells of its place (`here`, which match its unit by
    `lookup`): the row is hidden when either finds one. The first finds the cells that hold today and some day of the row;
    the second, the cells its days meet, when they hold every day of it between them. `said`: for a reader that says the
    row's values as they are stored (the activity log, the kept versions, the database viewer) the first finds the cells
    that hold its first or its last day too, once that day has come (`withheld_days`, the same rule in Python)."""
    first, last = (_day_ref(seal.model, path) for path in seal.day)
    meets, today = _day_filter(seal.model, seal.day), _today()
    now = meets & Q(from_on__lte=today, until_on__gte=today)
    if said:
        for day in (first, last):
            now |= Q(from_on__lte=day, until_on__gte=day) & Q(LessThanOrEqual(day, today))
    whole = (here.filter(meets).order_by().values(lookup)
             .annotate(_days=DaysTogether(DateRange(F('from_on'), F('until_on'), Value('[]'))))
             .filter(Q(Func(F('_days'), DateRange(first, _last_held(seal.model, seal.day[1]), Value('[]')),
                            template='(%(expressions)s)', arg_joiner=' @> ',
                            output_field=models.BooleanField()))))
    return here.filter(now), whole


def hidden(seal, part=None, depth=None, said=False):
    """The condition (a Q) that is true for the rows of `seal.model` hidden from whoever is looking when the query runs
    (`said`: from a reader that says their values as stored, `_standing`); None when the seal hides nothing. Nothing here
    knows the person: who is looking and what they are granted are read inside the statement when it is compiled (Viewing,
    the provider's subqueries)."""
    part = part or seal.part
    conditions = []
    if _provider is not None and (seal.work is not None or seal.unit or seal.system):
        hidden_work = HiddenWork(part, _provider.hidden_work(part))
        if seal.work is not None:
            lookup = f'{seal.work}__pk__in' if seal.work else 'pk__in'
            conditions.append(Q(**{lookup: hidden_work}))
        if seal.unit or seal.system:
            cells = _provider.cells().filter(work__in=hidden_work)
            days = _day_filter(seal.model, seal.day)
            for target, paths in (('unit', _paths(seal.unit)), ('system', _paths(seal.system))):
                for path in paths:
                    lookup, ref = _correlated(seal.model, path, target)
                    # The places the hidden cells lie on, asked for once a statement, before a row's own day is compared with
                    # their days: nearly every row lies on another place, and is not compared (ten years of records).
                    places = cells.filter(**{f'{lookup}__isnull': False}).values(lookup)
                    here = cells.filter(**{lookup: ref})
                    if seal.standing:
                        now, whole = _standing(seal, here, lookup, said)
                        met = Q(Exists(now)) | Q(Exists(whole))
                    else:
                        met = Q(Exists(here.filter(days)))
                    conditions.append(Q(**{f'{ref.name}__isnull': False}) & Q(_one_of(ref.name, places)) & met)
    for link in seal.via:
        # Its parent is one of the hidden ones. A row's parent is always there: the database holds its link. A kept version's
        # link is what the row said then, held by nothing (`over_versions`): with its parent gone for good, nobody can say
        # any more whether that was confidential, and the version is hidden.
        parent = seal.model._meta.get_field(link).related_model
        parent_hidden = _condition_of(parent, depth)
        if parent_hidden is not None:
            conditions.append(Q(Exists(unsealed(parent).filter(parent_hidden, pk=OuterRef(link)))))
            if _of_versions.get():
                conditions.append(Q(**{f'{link}__isnull': False}) & ~Q(Exists(unsealed(parent).filter(pk=OuterRef(link)))))
    if seal.any_of:
        # It has children and none is shown: one of them is hidden, and only then is a shown one looked for (CASE keeps the
        # order, and a value read keeps it a look-up a row: as a join the database read every shown child first).
        child, link = _child(seal.any_of)
        shown, child_hidden = _shown(child, part, depth).filter(**{link: OuterRef('pk')}), _condition_of(child, depth)
        if child_hidden is not None:
            unseen = Q(IsNull(Subquery(shown.order_by().values('pk')[:1]), True))
            if seal.there is not None:
                unseen &= ~Q(seal.there(part))
            conditions.append(Q(Case(When(Exists(unsealed(child).filter(child_hidden, **{link: OuterRef('pk')})),
                                          then=ExpressionWrapper(unseen, output_field=models.BooleanField())),
                                     default=Value(False), output_field=models.BooleanField())))
            if said and seal.made_by is not None:
                conditions.append(Q(Exists(unsealed(child).filter(seal.made_by, child_hidden, **{link: OuterRef('pk')}))))
    if seal.hidden_with:
        child, link = _child(seal.hidden_with)
        child_hidden = None if depth == 0 else hidden(seal_of(child), part, None if depth is None else depth - 1)
        if child_hidden is not None:
            conditions.append(Q(Exists(unsealed(child).filter(child_hidden, **{link: OuterRef('pk')}))))
    if seal.held_by:
        child, link = _child(seal.held_by)
        child_hidden = None if depth == 0 else hidden(seal_of(child), part, None if depth is None else depth - 1)
        if child_hidden is not None:
            children = unsealed(child).filter(**{link: OuterRef('pk')})
            conditions.append(Q(Exists(children.filter(child_hidden, _holds_now(child)))))
            conditions.append(Q(Exists(children.filter(child_hidden))) & ~Q(Exists(children.exclude(child_hidden))))
    if seal.lay and _provider is not None:
        conditions.append(Q(Exists(_lay(seal, _provider.cells().filter(
            work__in=HiddenWork(part, _provider.hidden_work(part)))))))
    if not conditions:
        return None
    result = conditions[0]
    for condition in conditions[1:]:
        result |= condition
    fact = seal.cls == FACT and seal.work is None and _provider is not None
    if fact and not hasattr(_provider, 'reach'):
        # A farm fact is shown to a person who holds Oversee (the role matrix): with no Reach to read it from, read in
        # the same statement.
        result &= ~Q(Exists(_provider.oversees()))
    # The system (a command, a named system read) and a person from whom nothing is hidden see every row, and their read
    # is not made longer by the condition (Sealed).
    return Q(Sealed(result, fact=fact))


def _holds_now(model):
    """The rows of a standing model (of two moments) that hold now, on the code's clock, as a cell's today is (`_today`)."""
    from django.utils import timezone
    first, last = seal_of(model).day
    now = Value(timezone.now(), output_field=models.DateTimeField())
    return Q(**{f'{first}__lte': now}) & (Q(**{f'{last}__isnull': True}) | Q(**{f'{last}__gt': now}))


def _lay(seal, cells):
    """The cells among `cells` a row sealed by where it lay (Seal.lay) is on: those that hold, on its moment's day, the place
    of the row of the other model with the same link that held at that moment."""
    from django.apps import apps
    label, link, own, moment = seal.lay
    other = apps.get_model(label)
    first, last = seal_of(other).day
    at = OuterRef(OuterRef(moment))
    held = unsealed(other).filter(Q(**{f'{last}__isnull': True}) | Q(**{f'{last}__gt': at}), is_deleted=False,
                                  **{link: OuterRef(OuterRef(own)), f'{first}__lte': at})
    there = Q()
    for target, paths in (('unit', _paths(seal_of(other).unit)), ('system', _paths(seal_of(other).system))):
        for path in paths:
            there |= Q(**{f'{target}__isnull': False}) & Q(Exists(held.filter(**{path: OuterRef(target)})))
    return cells.filter(_day_filter(seal.model, moment)).filter(there)


def cells_read_once(sql):
    """`sql`, a condition asked row by row (HiddenRows, core.audit.HiddenEntries, core.versions), as one that reads the sealed
    cells once: they stand before it under their own name, so the few there are are found once and the database plans their
    view once instead of at every mention. A condition that asks nothing of them (an account's log) stays as it is."""
    from django.db import connection
    table = connection.ops.quote_name(_provider.cells().model._meta.db_table)
    return f'(WITH {table} AS MATERIALIZED (SELECT * FROM {table}) SELECT {sql})' if table in sql else f'({sql})'


def _shown(model, part, depth):
    """The rows of a parent or child model the person may see: every row as stored, narrowed by its seal alone (`depth`
    None), or, for a bounded reading, its own condition that far. Never through a manager that also leaves rows out for
    another reason: a voided or deleted parent is not a hidden one, and a child of it stays as visible as it was
    (review W1: a voided harvest kept its record, a deleted sensor rule its alarms)."""
    if depth is None:
        return narrow(unsealed(model))
    condition = _condition_of(model, depth)
    rows = unsealed(model)
    return rows if condition is None else rows.exclude(condition)


def _condition_of(model, depth):
    """The seal's own condition on the rows of a parent or child model (`_shown` leaves them out by it), as deep as `depth`
    (None: to its end); None when nothing of them is hidden."""
    seal = seal_of(model)
    if depth == 0 or seal is None or not seal.filters:
        return None
    return hidden(seal, None, None if depth is None else depth - 1)


def unsealed(model):
    """Every row of `model` as stored, for the seal's own reads (the condition's parents and children, the stamp, the
    log's read-time rule): never through a manager, since a model's base manager may be sealed itself (base_manager_name
    = 'all_objects': the escape, harvest, delivery and opening-balance records), and narrowed it leaves out the very
    rows the seal asks for: a rule that looks for the hidden rows then finds none and hides nothing."""
    return models.QuerySet(model)


# ---- counting and asking through a relation into a sealed model --------------------------------------------------------
def _through(model, link, conditions, where):
    """The rows of `model` the viewer of the moment may see (its own manager: sealed, and live where the manager keeps
    only live rows) whose `link` points at the outer row. A model sealed ABOUT another (its rows filtered by no manager:
    the log's, the versions') is refused: its manager would not narrow it."""
    seal = seal_of(model)
    if seal is not None and seal.mode == ABOUT:
        raise ValueError(f'{model._meta.label} is sealed about its records: its manager narrows nothing to count by.')
    return model._default_manager.filter(*conditions, **where, **{link: OuterRef('pk')}).order_by()


def count_of(rows, by):
    """THE count of `rows` per outer row, as an annotation: `rows` a queryset tied to the outer row (an OuterRef in its
    filter) through the field `by` names, counted in a subquery of its own (its manager's, so a sealed model's rows
    are counted as the person may read them; and a record's edit locks its row, which a GROUP BY refuses), 0 when none.
    The one copy (the sensors', the monitoring templates', the experiments' and the tasks' counts read it)."""
    found = rows.order_by().values(by).annotate(guard_n=models.Count('pk')).values('guard_n')[:1]
    return Coalesce(models.Subquery(found, output_field=models.IntegerField()), Value(0))


def visible_count(model, link, *conditions, **where):
    """How many rows of `model` the viewer may see point at the outer row through `link` (and meet `conditions` and
    `where`): an annotation for a query of the records `link` points at, 0 when none. THE way to count through a relation
    into a sealed model: a join (`Count('weighings')`) passes no manager and counts the rows hidden from the person too
    (feed-plan REVIEW-4: a weighing in a sealed tank counted on the weight sources' list). core/tests_sealing.py names
    every join into a sealed relation that remains, with why it reads nothing hidden."""
    return count_of(_through(model, link, conditions, where), link)


def visible_exists(model, link, *conditions, **where):
    """Whether a row of `model` the viewer may see points at the outer row through `link` (`visible_count`'s question):
    for a filter or an annotation, where a join (`filter(assignments__...)`, `exclude(system_links__...)`) would find the
    rows hidden from the person too."""
    return Exists(_through(model, link, conditions, where))


def _child(spec):
    from django.apps import apps
    label, link = spec
    return apps.get_model(label), link


# ---- the works a record lies in (the change token's stamp) ------------------------------------------------------
# A record whose works could not be read (its row or a parent's is gone): hidden from whoever has any work hidden
# (core.audit.revision).
UNKNOWN = '*'


def _links_of(seal):
    """The models a seal follows: its parents (`via`) and its children (`any_of`, `hidden_with`, `held_by`)."""
    found = [seal.model._meta.get_field(link).related_model for link in seal.via]
    return found + [_child(spec)[0] for spec in (seal.any_of, seal.hidden_with, seal.held_by) if spec]


def seal_depth(model, _path=()):
    """How many parents and children deep `model`'s seal reaches before every link ends on a record sealed by its own
    cells or work (0 for such a record): read from the seals themselves, so the stamp and the activity log's read-time
    rule follow every path to its end, however long a later seal makes it (an acknowledgement: its alarm, the alarm's
    sensor event, the event's rule, the rule's channel, the channel's bindings: five; landing review L4, W2). A seal
    that leads back to itself is refused."""
    label = model._meta.label
    if not _path and label in _depths:
        return _depths[label]
    seal = seal_of(model)
    if seal is None or not seal.filters:
        return 0
    if label in _path:
        raise ValueError(f'The seals lead in a circle: {" -> ".join((*_path, label))}.')
    found = max((1 + seal_depth(linked, (*_path, label)) for linked in _links_of(seal)), default=0)
    if not _path:
        _depths[label] = found
    return found


_depths = {}        # seal_depth's answers, read again whenever a seal is declared


def _seals_reached(model, depth=None):
    """The seals of `model` and of every parent and child its seal follows (via, any_of, hidden_with), to its end."""
    depth = seal_depth(model) if depth is None else depth
    seal = seal_of(model)
    if seal is None or not seal.filters or depth < 0:
        return []
    found = [seal]
    for link in seal.via:
        found += _seals_reached(model._meta.get_field(link).related_model, depth - 1)
    for spec in (seal.any_of, seal.hidden_with, seal.held_by):
        if spec:
            found += _seals_reached(_child(spec)[0], depth - 1)
    return found


def stamp_parts(model):
    """The parts a record of `model` is sealed with, its own and those of the parents and children its seal follows, and
    the parts its log entries hold (`log_parts`): the change token leaves out an entry about it when one of its works
    is hidden from the person for any of them."""
    seal = seal_of(model)
    return sorted({each.part for each in _seals_reached(model)} | set(seal.log_parts if seal is not None else ()))


def stamp_shows_overseer(model):
    """Whether a holder of Oversee reads every record of `model` (a farm fact all the way down its parents and
    children, core.sealing.hidden): the change token then never leaves an entry about it out for them."""
    return all(seal.cls == FACT and seal.work is None for seal in _seals_reached(model))


def any_cell():
    """Whether any cell exists: with none, no record of the farm lies in one."""
    return _provider is not None and _provider.cells().exists()


class PlaceWorks:
    """Whose confidential work a unit or a system is or was on a moment's day, for the code that runs as the system and must
    know it: who keeps a sealed alarm's fish (experiments.sealing.keepers_of), an open alarm whose tank changed hands and a
    value an alarm may not say (alarms/sources.py). Every cell, whatever its audience and whoever is looking, on its own
    site's clock (`day_on` with the cell's `zone`), read once, at the first question: one statement an object, so a pass
    makes one and hands it down. Not a cache across passes."""

    def __init__(self):
        self._cells = None

    def any(self):
        """Whether any cell exists."""
        return bool(self._read())

    def _read(self):
        if self._cells is None:
            from zoneinfo import ZoneInfo
            self._cells = defaultdict(list)
            for unit, system, first, last, work, zone in (() if _provider is None else _provider.cells().values_list(
                    'unit', 'system', 'from_on', 'until_on', 'work', 'zone')):
                for place in (('unit', unit), ('system', system)):
                    if place[1]:
                        self._cells[(place[0], str(place[1]))].append((first, last, str(work), ZoneInfo(zone)))
        return self._cells

    def at(self, unit_id, system_id, moment):
        """The ids (text) of the work whose cells hold the unit or the system on `moment`'s day."""
        if moment is None or not self.any():
            return frozenset()
        return frozenset(work for kind, place in (('unit', unit_id), ('system', system_id)) if place
                         for first, last, work, zone in self._cells.get((kind, str(place)), ())
                         if first <= day_on(moment, zone) <= last)

    def of_other(self, unit_id, system_id, moment, kept_at):
        """Whether what was measured at the place at `moment` is confidential work's that does not hold it at `kept_at`, the
        moment that seals the record about to keep it (an alarm's opening): such a record is read by people the measured
        value is not for, so it never says it."""
        return bool(self.at(unit_id, system_id, moment) - self.at(unit_id, system_id, kept_at))


def works_of(model, pks, depth=None, cells=None, said=True):
    """{pk as text: set of work ids as text} for the rows `pks` of `model`, read as the system (base managers, no
    viewer): every piece of confidential work whose seal reaches the row now, whatever its audience: its own work, each
    cell it lies in (on its day; a master record today), and those of the parents (`via`) and children (`any_of`,
    `hidden_with`) its seal follows. It is the seal read the other way round, from the row to the works, along the same
    paths (`_correlated`, `_day_filter`): a superset of the works for which a viewer's seal hides the row, never less
    (core/tests_sealing.py holds the two together). It follows the seal to its end (`seal_depth`); a row that is not
    there gives UNKNOWN.

    The activity log stamps each entry with it when the entry is written (core.audit.stamp), so the change token leaves
    out a change to a record of work hidden from the person looking without reading the seal on every poll.

    `cells`: whether any cell exists (read once per call tree): with none, no row lies in a cell, and the cells are
    not looked up row by row (a farm without experiments, the alarm pass's thousands of entries). `said`: `_standing`'s."""
    depth = seal_depth(model) if depth is None else depth
    found = {str(pk): set() for pk in pks}
    seal = seal_of(model)
    if not found or seal is None or not seal.filters:
        return found
    if depth < 0:
        return {pk: {UNKNOWN} for pk in found}
    # An id that is not one of the model's (a log entry written by hand, a record type shared by name) names no row.
    keys = {}
    for pk in found:
        try:
            keys[str(model._meta.pk.to_python(pk))] = pk
        except (ValueError, TypeError, ValidationError):
            found[pk].add(UNKNOWN)
    from django.contrib.postgres.aggregates import ArrayAgg
    from django.contrib.postgres.expressions import ArraySubquery
    columns = {}
    if _provider is not None and seal.work is not None:
        columns['_work'] = models.F(f'{seal.work}__pk' if seal.work else 'pk')
    if cells is None:
        cells = any_cell()
    if cells and (seal.unit or seal.system):
        days = _day_filter(model, seal.day)
        for target, paths in (('unit', _paths(seal.unit)), ('system', _paths(seal.system))):
            for path in paths:
                lookup, ref = _correlated(model, path, target)
                here = _provider.cells().filter(**{lookup: ref})
                if seal.standing:
                    now, whole = _standing(seal, here, lookup, said)
                    columns[f'_cells{len(columns)}'] = ArraySubquery(now.values('work'))
                    columns[f'_cells{len(columns)}'] = Subquery(whole.annotate(_works=ArrayAgg('work')).values('_works'))
                else:
                    columns[f'_cells{len(columns)}'] = ArraySubquery(here.filter(days).values('work'))
    if cells and seal.lay:
        columns['_lay'] = ArraySubquery(_lay(seal, _provider.cells()).values('work'))
    rows = unsealed(model).filter(pk__in=list(keys)).annotate(**columns).values('pk', *columns, *seal.via)
    parents = {link: {} for link in seal.via}
    present = set()
    for row in rows:
        key = keys.get(str(row['pk']), str(row['pk']))
        present.add(key)
        for name in columns:
            value = row[name]
            found[key].update(str(each) for each in (value if isinstance(value, list) else [value]) if each is not None)
        for link in seal.via:
            if row[link] is not None:
                parents[link].setdefault(str(row[link]), []).append(key)
    for key in set(keys.values()) - present:
        found[key].add(UNKNOWN)
    for link, children in parents.items():
        theirs = works_of(model._meta.get_field(link).related_model, list(children), depth - 1, cells)
        for parent, rows_of in children.items():
            for key in rows_of:
                found[key].update(theirs[parent])
    for spec in (seal.any_of, seal.hidden_with):
        if spec:
            child, link = _child(spec)
            pairs = list(unsealed(child).filter(**{f'{link}__in': list(present)}).values_list('pk', link))
            theirs = works_of(child, [pk for pk, _parent in pairs], depth - 1, cells)
            for pk, parent in pairs:
                found[str(parent)].update(theirs[str(pk)])
    if seal.held_by:
        # those of the child that holds the row now, and, when every child is some work's, theirs: what its seal hides it by
        child, link = _child(seal.held_by)
        held = unsealed(child).filter(**{f'{link}__in': list(present)})
        now = set(held.filter(_holds_now(child)).values_list('pk', flat=True))
        theirs, of_all = defaultdict(list), works_of(child, held.values_list('pk', flat=True), depth - 1, cells, said=False)
        for pk, parent in held.values_list('pk', link):
            theirs[str(parent)].append(of_all[str(pk)])
            if pk in now:
                found[str(parent)].update(of_all[str(pk)])
        for parent, works in theirs.items():
            if all(works):
                found[parent].update(*works)
    return found


@functools.cache
def places_of(model):
    """{column: field name} of the model's own columns its seal reads: the unit, the system, the day, the parent or the work
    it is sealed by. A save that writes another value into one of them can take the row out of a cell (core.audit notes the
    works it lay in first); no other save can."""
    seal = seal_of(model)
    if seal is None or not seal.filters:
        return {}
    paths = [*_paths(seal.unit), *_paths(seal.system), *_paths(seal.day), *([seal.work] if seal.work else []), *seal.via]
    fields = [model._meta.get_field(path.split('__')[0]) for path in paths if path != 'pk']
    return {field.attname: field.name for field in fields if field.concrete and not field.many_to_many}


@functools.cache
def linked_by(model):
    """The many-to-many tables (models) that hold the units or systems `model` is sealed by (a treatment's units)."""
    seal = seal_of(model)
    if seal is None or not seal.filters:
        return frozenset()
    fields = [model._meta.get_field(path.split('__')[0]) for path in (*_paths(seal.unit), *_paths(seal.system)) if path != 'pk']
    return frozenset(field.remote_field.through for field in fields if field.many_to_many)


@functools.cache
def sealed_with(model):
    """[(model, link)] of the records sealed with a row of `model` (`any_of`, `hidden_with`, `held_by`), and the row's link
    to them."""
    return [(seal.model, link) for seal in registry() if seal.filters for label, link in
            (spec for spec in (seal.any_of, seal.hidden_with, seal.held_by) if spec) if label == model._meta.label]


def narrow(queryset, part=None, said=False):
    """`queryset` without the rows hidden from the viewer of the moment. `said`: for a reader that says their values as they
    are stored (the database viewer), the rows with a day withheld from them are left out too (`_standing`)."""
    seal = seal_of(queryset.model)
    if seal is not None and seal.mode == ABOUT:
        return seal.rows(queryset)
    if seal is None and _needs_a_seal(queryset.model):
        raise NotDeclared(f'{queryset.model._meta.label} is read before its seal is declared (core.sealing.declare_every_app).')
    if seal is None or not seal.filters:
        return queryset
    if _building.get():
        # Inside HiddenRows's build (a parent's or child's manager): its condition, built now, compiled with the rest.
        condition = hidden(seal, part, said=said)
        return queryset if condition is None else queryset.exclude(condition)
    return queryset.exclude(Q(HiddenRows(seal, part, said=said)))


# While HiddenRows builds the seal's condition: the managers it reads (parents, children) add theirs built at once, so
# one statement nests one HiddenRows, never one per level (a compile inside a compile per level ran out of stack).
_building = contextvars.ContextVar('sealing_building', default=False)


# While a statement is built that reads the kept versions of a table under the table's own name (core.versions).
_of_versions = contextvars.ContextVar('sealing_of_versions', default=False)


@contextmanager
def over_versions():
    """The seal's conditions built (and the reads compiled) inside are asked of kept versions, not of the rows as they stand:
    what a version names may be gone (`hidden`, its links)."""
    token = _of_versions.set(True)
    try:
        yield
    finally:
        _of_versions.reset(token)


class HiddenRows(models.Expression):
    """The rows of a sealed model hidden from whoever is looking, as a condition on the row a read has found, built when the
    SQL is compiled and only then: for the system, for a person from whom nothing is hidden and, for a farm fact, for a
    holder of Oversee it is FALSE and nothing of the seal is built at all; for anyone else it is `EXISTS (this row, when
    `hidden(seal)` is true of it)`, a subquery of its own over the row's own columns (`FoundRow`). Never `pk IN (every hidden
    row)`: that had the database judge the whole table to show a page of it (151,062 water samples for 288 of them: 12 s,
    and with ten years of records one confidential trial made Water and Production unusable for everyone outside it).
    Nor the row looked up again by its key: joined to the table once more, the database chose, by its guess of how many rows
    are hidden, to judge them all again for every batch of a list (150 s for 399).
    Building the seal's condition (its parents' and children's managers, each with theirs) when a manager is touched cost
    more than the reads it narrowed (the alarm outbox's round: 2.5 s of 3.7 s, run 45649043541), so it is never built for a
    read that does not need it."""

    contains_aggregate = False

    def __init__(self, seal, part=None, columns=(), said=False):
        super().__init__(output_field=models.BooleanField())
        self.seal, self.part, self.columns, self.said = seal, part, columns, said

    def __repr__(self):
        return f'HiddenRows({self.seal.model._meta.label})'

    def get_source_expressions(self):
        return [*self.columns]

    def set_source_expressions(self, expressions):
        self.columns = expressions

    def resolve_expression(self, query=None, allow_joins=True, reuse=None, summarize=False, for_save=False):
        copy = self.copy()
        # The columns of the sealed row, resolved in its own query only: a read put into another query is resolved against
        # that one too, where they are what they were (`pk__in=<a manager's read>`).
        names = (field.attname for field in self.seal.model._meta.concrete_fields)
        copy.columns = [column.resolve_expression(query, allow_joins, reuse, summarize)
                        for column in self.columns or map(models.F, names)]
        return copy

    def get_group_by_cols(self):
        return []

    def as_sql(self, compiler, connection):
        rows = _hidden_rows(self.seal, self.part, self.said)
        if rows is None:
            return 'FALSE', []
        query = rows.values('pk').query
        alias = query.get_initial_alias()
        query.alias_map[alias] = FoundRow(alias, self.seal.model, [compiler.compile(column) for column in self.columns])
        inner, params = query.get_compiler(connection=connection).as_sql()
        # The hidden cells once for the whole condition: planned at every mention, the view they come from cost more than the
        # read of a short list.
        return cells_read_once(f'EXISTS ({inner})'), params


class FoundRow(BaseTable):
    """In a FROM, under a model's own table name, the one row the query around it has found: its columns as they stand there
    (`columns`: the compiled ones of the model's fields, in their order). The model's table is not read."""

    def __init__(self, alias, model, columns):
        super().__init__(model._meta.db_table, alias)
        self.model, self.columns = model, columns

    def as_sql(self, compiler, connection):
        quote = connection.ops.quote_name
        named = ', '.join(f'{sql} AS {quote(field.column)}'
                          for field, (sql, _params) in zip(self.model._meta.concrete_fields, self.columns, strict=True))
        return f'(SELECT {named}) {quote(self.table_alias)}', [each for _sql, params in self.columns for each in params]


def _hidden_rows(seal, part=None, said=False):
    """The rows of `seal.model` hidden from whoever is looking (a queryset of the rows as stored, the seal's condition
    built now), or None when the seal hides none of them from them: the system, a person from whom nothing is hidden, a
    holder of Oversee for a farm fact. HiddenRows and `hidden_among` read it."""
    if who() is None:
        return None
    fact = seal.cls == FACT and seal.work is None and _provider is not None
    found = _reach_of_person()
    if found is not None and (not any(found.hidden.values()) or (fact and found.oversee)):
        return None
    # Built once for the reads of a request: it knows nothing of the person, and a page asks the same table many times.
    return memo(('hidden rows', seal.model, part, said, _of_versions.get(), this_minute()), lambda: _built(seal, part, said))


def _built(seal, part, said=False):
    token = _building.set(True)
    try:
        condition = hidden(seal, part, said=said)
        return None if condition is None else unsealed(seal.model).filter(condition).order_by()
    finally:
        _building.reset(token)


def hidden_among(model, ids):
    """The ids among `ids` of the rows of `model` hidden from whoever is looking, in one statement driven by those ids
    (`pk IN ids AND the seal's condition`): what a question about given rows asks (the alarm router: which of a pass's
    alarms lie on a sealed cell, which of those a person may see): the hidden ones themselves, where a manager's read
    leaves them out."""
    ids = list(ids)
    seal = seal_of(model)
    rows = _hidden_rows(seal) if ids and seal is not None and seal.filters else None
    return set() if rows is None else set(rows.filter(pk__in=ids).values_list('pk', flat=True))


def hidden_places(model, places, part=None, own=False):
    """THE seal's rule asked of rows not written yet (core-fixes-6 A1, the write paths' primitive): the places among
    `places` on which a row of `model` would be hidden from whoever is looking. A place is (unit id, day) for a model
    dated by a day (a stock line, a feeding, a sea-lice count), or (unit id, (first, last)) for one that spans days (a
    treatment; `last` None: it runs on). A standing row's days are asked of `hidden_cells`. It is `hidden_among` of the
    row the place would hold, before the row exists: a write asks it of its own day before it reads anything of that day
    (the book, the fast, the withdrawal box), and a message about another record asks it of that record's unit and day
    before it names them
    (farm.stock.services.refuse_withheld, `_explain`, step 5's questions). One statement over the provider's cells whose
    work is hidden from the person for the seal's part (HiddenWork, as the seal's own condition reads it), with the
    seal's rule for a farm fact (a holder of Oversee sees it) and its days' rule (`_day_filter`: a day inside a cell's
    days, a span that meets them); empty for the system, for a person from whom nothing is hidden and for a holder of
    Oversee, with no statement. Only a model sealed by its unit and its day (a date, or two) is asked: any other seal
    raises, never answers "shown" (fail closed). `own`: a model sealed by its unit and its day and also with its parents
    (`via`: a plan of a harvest with its batch, its destination and the operation that fulfils it) is answered for its
    unit and its day, for a write whose parents are its writer's own choices among what they may see (a form's choices
    are read through the sealed managers): the caller answers for the parents (core-fixes-6a-2 B3)."""
    places = list(dict.fromkeys(places))
    seal = seal_of(model)
    if seal is None or not seal.filters:
        return set()
    spans = isinstance(seal.day, tuple)
    days = seal.day if spans else (seal.day,)
    if (not _paths(seal.unit) or seal.system or seal.work is not None or (seal.via and not own) or seal.any_of
            or seal.hidden_with or seal.held_by or seal.lay or seal.standing
            or seal.day is None or any(not isinstance(_field_path(model, path)[-1], models.DateField)
                                       or isinstance(_field_path(model, path)[-1], models.DateTimeField)
                                       for path in days)):
        raise ValueError(f'{model._meta.label}: hidden_places asks of rows sealed by their unit and their day only.')
    for _unit, day in places:
        if isinstance(day, tuple) != spans:
            raise ValueError(f'{model._meta.label}: a place is (unit, {"(first, last)" if spans else "day"}).')
    if not places or _provider is None or who() is None:
        return set()
    fact = seal.cls == FACT
    found = _reach_of_person()
    if found is not None and (not any(found.hidden.values()) or (fact and found.oversee)):
        return set()
    part = part or seal.part
    cells = _provider.cells().filter(work__in=HiddenWork(part, _provider.hidden_work(part)))
    if fact and not hasattr(_provider, 'reach'):
        cells = cells.filter(~Exists(_provider.oversees()))
    days = {place: tuple(each or edge for each, edge in zip(place[1] if spans else (place[1], place[1]), (date.min, date.max)))
            for place in places}
    # The cells of those units over all those days in one plain condition, each place held against its unit's below: a walk
    # asks of a thousand unit-days, and a condition a place was longer to write and to plan than to answer.
    met = defaultdict(list)
    for unit, begins, until in (cells.filter(unit__in={unit for unit, _day in places},
                                             until_on__gte=min(first for first, _last in days.values()),
                                             from_on__lte=max(last for _first, last in days.values()))
                                .values_list('unit', 'from_on', 'until_on')):
        met[str(unit)].append((begins, until))
    return {place for place, (first, last) in days.items()
            if any(until >= first and begins <= last for begins, until in met.get(str(place[0]), ()))}


def made_unseen(model):
    """The ids of the rows of `model` whose making (Seal.made_by: a batch's stocking) is hidden from whoever is looking: what
    it fixed on them is withheld, in words. Read once a request; empty, with no query, for the system and for a person from
    whom nothing is hidden."""
    seal = seal_of(model)
    child, link = _child(seal.any_of)
    return frozenset(row[0] for row in hidden_values(child, link, where=seal.made_by))


def hidden_values(model, *names, where=Q()):
    """{the values `names` of each row of `model` hidden from whoever is looking}, of those `where` names: for a page that says
    in words that something of its own rests on one (the day fish were last weighed). Read once a request, never shown;
    empty, with no query, for the system and for a person from whom nothing is hidden."""
    def read():
        rows = _hidden_rows(seal_of(model))
        return frozenset() if rows is None else frozenset(rows.filter(where).values_list(*names))
    return memo(('hidden values', model, names, where, this_minute()), read)


def withheld_days(row):
    """The names of the day columns of a standing row (Seal.standing) whose day is withheld from whoever is looking: it has
    come, and lies inside a cell hidden from them. Every page that says such a row says so in words in its place (never the
    day, never the cell's first or last one), and none of them is written by the person. A day ahead is none of them: it is
    said and taken as stored, so nothing tells that the unit is booked. Empty for the system, for a person from whom
    nothing is hidden and for a holder of Oversee. The same rule in SQL: `_standing` with `said`."""
    seal = seal_of(type(row))
    if seal is None or not seal.standing:
        raise ValueError(f'{type(row)._meta.label} is no standing row.')
    found = hidden_cells(type(row))
    cells = [cell for place in _places_of_row(seal, row) for cell in found.get(place, ())] if found else ()
    return frozenset(path for path in seal.day if (value := getattr(row, path)) is not None
                     and any(first <= (day_on(value, zone) if isinstance(value, datetime) else value) <= min(last, today)
                             for first, last, today, zone in cells))


def _places_of_row(seal, row):
    """The ids (text) of the units and systems a row lies on, by its seal's paths ('point__unit')."""
    for path in (*_paths(seal.unit), *_paths(seal.system)):
        *links, last = path.split('__')
        held = row
        for link in links:
            held = held and getattr(held, link)
        if held is not None and getattr(held, f'{last}_id') is not None:
            yield str(getattr(held, f'{last}_id'))


def hidden_cells(model):
    """{unit or system id as text: ((first day, last day, today on its site's clock, that clock), ...)} of the cells that
    hide rows of `model`, a standing one, from whoever is looking; empty where `withheld_days` is. Read once a request, and
    never shown."""
    seal = seal_of(model)
    if _provider is None or who() is None:
        return {}
    found, fact = _reach_of_person(), seal.cls == FACT
    if found is not None and (not any(found.hidden.values()) or (fact and found.oversee)):
        return {}

    def read():
        from zoneinfo import ZoneInfo
        cells = _provider.cells().filter(work__in=HiddenWork(seal.part, _provider.hidden_work(seal.part)))
        if fact and not hasattr(_provider, 'reach'):
            cells = cells.filter(~Exists(_provider.oversees()))
        found = {}
        for unit, system, first, last, zone in cells.values_list('unit', 'system', 'from_on', 'until_on', 'zone'):
            zone = ZoneInfo(zone)
            for place in (unit if seal.unit else None, system if seal.system else None):
                if place is not None:
                    found.setdefault(str(place), []).append((first, last, cell_today(zone), zone))
        return found
    return memo(('hidden cells', model, this_minute()), read)


def hidden_times(model):
    """{unit or system id as text: ((from, until), ...)}: `hidden_cells` as the moments they have held so far, from the first
    day's start to the end of the last one (or of today) on the cell's clock: what a record of moments (a reading) is cut
    by. A cell ahead is left out: nothing tells that the place is booked."""
    return {place: tuple((datetime.combine(first, time(), zone),
                          datetime.combine(min(last, today) + timedelta(days=1), time(), zone))
                         for first, last, today, zone in cells if first <= today)
            for place, cells in hidden_cells(model).items()}


class StandingRow:
    """What the model of a standing row (Seal.standing) says its days with, on every page, in every message and file."""

    WITHHELD_DAYS = {}          # {day column: what it says in the place of a day that is withheld}: never the day, nor why

    @property
    def withheld(self):
        """The names of its days that are not for whoever is looking (`withheld_days`)."""
        return withheld_days(self)

    def said(self, field, words=None):
        """One of the row's days as whoever is looking may read it (`words` of it; its usual date or moment without): what
        WITHHELD_DAYS says where it is not for them, '' where there is none."""
        value = getattr(self, field)
        if value is None:
            return ''
        if field in self.withheld:
            return str(self.WITHHELD_DAYS[field])
        return words(value) if words is not None else self.say_day(value)

    def say_day(self, value):
        from django.utils import formats
        return formats.date_format(value, 'DATE_FORMAT')


def newest_first(model, field):
    """The order of the rows of a standing model by the day `field`, the newest first: a row whose day is withheld from
    whoever is looking before them all, for its place among the others would tell the day."""
    seal, withheld = seal_of(model), Q()
    moments = isinstance(model._meta.get_field(field), models.DateTimeField)
    for place, held in (hidden_times(model) if moments else hidden_cells(model)).items():
        here = functools.reduce(lambda one, other: one | other,
                                (Q(**{path: place}) for path in (*_paths(seal.unit), *_paths(seal.system))))
        for first, last, *rest in held:
            withheld |= here & (Q(**{f'{field}__gte': first, f'{field}__lt': last}) if moments else
                                Q(**{f'{field}__gte': first, f'{field}__lte': min(last, rest[0])}))
    if not withheld:
        return F(field).desc()
    return Case(When(withheld, then=None), default=F(field)).desc(nulls_first=True)


class SealedMixin:
    """A manager whose rows are narrowed for the viewer of the moment (the model's seal says how)."""

    def get_queryset(self):
        return narrow(super().get_queryset())


def sealed(manager_class):
    """`manager_class` with the seal: SealedMixin first, so its narrowing wraps whatever the manager reads."""
    return type(f'Sealed{manager_class.__name__}', (SealedMixin, manager_class), {})


# ---- reading as someone, the request ----------------------------------------------------------------------------
class SealingMiddleware:
    """Gives each request its viewer (the signed-in person; what they are granted is read with the rows) and keeps it
    for a streamed answer's generator. An answer made from sealed records for a signed-in person is never cached."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        lazy = _Lazy(getattr(request, 'user', None))
        token = _current.set(lazy)
        try:
            response = self.get_response(request)
        finally:
            _current.reset(token)
        if response.streaming:
            response.streaming_content = _carried(response.streaming_content, lazy)
        if lazy.read and lazy.light is not None and lazy.light.user_id is not None                 and 'Cache-Control' not in response:
            # A page made from sealed records for a signed-in person: never kept by a browser or a proxy.
            response['Cache-Control'] = 'no-store'
        return response


def _carried(content, lazy):
    """The chunks of a streamed answer, each made as the request's person."""
    chunks = iter(content)
    while True:
        token = _current.set(lazy)
        try:
            chunk = next(chunks)
        except StopIteration:
            return
        finally:
            _current.reset(token)
        yield chunk


# ---- the read log -----------------------------------------------------------------------------------------------
def log_access(kind, entity_type, entity_id, part='', route='', reason=''):
    """One row of the read log (core.AccessEvent) for the viewer of the moment: a view, an export, a refusal, an
    `oversee` read of a cell's facts or a superuser's `support` read. Reading as the system logs nothing."""
    from . import readlog
    current = viewer()
    if current is None or current.user_id is None:
        return None
    return readlog.write(current, kind, entity_type, entity_id, part, route, reason)


def log_accesses(kind, entity_type, entity_ids, part='', route='', reason=''):
    """`log_access` for several records at once, one row each (in the order given, once per record), in one statement:
    a page that shows many (the Oversee cards of a wall) logs them without a write per card."""
    from . import readlog
    current = viewer()
    entity_ids = list(dict.fromkeys(str(each) for each in entity_ids))
    if current is None or current.user_id is None or not entity_ids:
        return []
    return readlog.write_many(current, kind, entity_type, entity_ids, part, route, reason)
