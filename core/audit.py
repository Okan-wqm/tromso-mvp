"""Writing the audit log. Call these inside the same transaction as the change they describe, so a
change is never stored without its log row (or the other way round).

The log is language-neutral at rest: labels, record types and enumerated values are stored as their
English msgids whatever language the person who made the change was using, an enumerated value with the
context of its label, and shown translated (AuditLog.shown_changes); a date is stored ISO and a number with a
point, and shown the way the reader's language writes them (`spoken`). Build every snapshot inside
`source_language()` (core.crud does); a person's own text (names, descriptions, reasons) is stored as written, and
neither translated nor turned when it is shown (core.logwords says which words are a person's)."""
import contextvars
import functools
import hashlib
import hmac
import re
import warnings
from contextlib import contextmanager
from datetime import timedelta

from django.apps import apps
from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import connection, models
from django.db.models import Max
from django.db.models.signals import m2m_changed, pre_delete, pre_save
from django.utils import translation
from django.utils.functional import Promise
from django.utils.translation import gettext, gettext_lazy as _, gettext_noop

from . import logwords, sealing, sentences
from .models import AuditLog
from .sentences import Sentence, context_of
from .text import capfirst


# Record types whose entries only some people may read in the activity log: {entity type: permission}. An app that
# keeps personal records (hr) registers them when it is ready; the log lists the others to everyone who may open it.
_restricted = {}


def restrict(entity_type, perm):
    """The log's entries about `entity_type` (its English name, `entity_type_of`) are shown only to people who
    hold `perm`: the activity log's list, its filters and its counts leave them out for everyone else."""
    _restricted[entity_type] = perm


def hidden_types(user):
    """The record types whose log entries `user` may not read."""
    return [entity_type for entity_type, perm in _restricted.items() if not user.has_perm(perm)]


def readable(user, entries=None):
    """The log entries `user` may read: every one but those of a restricted record type they lack the permission for,
    and those about a record the viewer of the moment may not see (core.sealing: a sealed cell's records, decided at
    read time from the same seals, and the works each entry was stamped with when written, `stamp`)."""
    entries = AuditLog.objects.all() if entries is None else entries
    hidden = hidden_types(user)
    # The rows about records the person may not see are left out by the log's own manager (AuditLogManager, the ABOUT
    # rule, `sealed_out`): every AuditLog queryset carries it.
    return entries.exclude(entity_type__in=hidden) if hidden else entries


def entity_types(model):
    """Every name a row about a record of `model` may give it: the log's (its own, that of each tab that serves it, and what
    its services call it besides: `log_names`, a conversation that is a channel) and the model's label
    (`app_label.model_name`, as the form keys name it: core.models.EntryKey, review L8), so the rule that hides such rows
    with their record matches them all."""
    from .crud import Resource
    return sorted({entity_type_of(model), model._meta.label_lower, *getattr(model, 'log_names', ()),
                   *(tab.entity_type() for tab in Resource.registry if tab.model is model)})


def sealed_out(entries):
    """`entries` without those about a record whoever is looking may not see (core.sealing's ABOUT rule: the activity
    log, the read log, the form keys). Decided when the statement is compiled, never when the queryset is built
    (`HiddenEntries`, as core.sealing.HiddenRows: landing review 2, N6): nothing is built for a reader from whom nothing
    is hidden, and a queryset built in one context and read in another is narrowed for its reader."""
    return entries.exclude(models.Q(HiddenEntries(entries.model)))


def about(entity_type, pk=None):
    """The log of one kind of record (`entity_type`: the name its entries have, or every name they may have,
    `entity_types`), of the one record `pk` when it is given (or a reference to one, in a subquery), newest first, as
    whoever is looking may read it: what `AuditLog.objects.filter(entity_type=…, entity_id=…)` gives, with the seals of
    that kind of record alone. The whole condition holds a statement for every sealed model; the database took seconds to
    plan it, on every page with a History, for each person from whom some work is hidden. A read of the log that knows
    what kind of record it asks about reads it here."""
    kinds = tuple(entity_type) if isinstance(entity_type, (list, tuple)) else (str(entity_type),)
    entries = sealing.unsealed(AuditLog).filter(entity_type__in=kinds).exclude(models.Q(HiddenEntries(AuditLog, kinds)))
    return entries if pk is None else entries.filter(entity_id=pk if hasattr(pk, 'resolve_expression') else str(pk))


class HiddenEntries(models.Expression):
    """The rows of an ABOUT model (the activity log, the read log, the form keys) about a record hidden from whoever is
    looking, as a condition on the rows' own columns, built when the SQL is compiled: FALSE for the system and for a
    person from whom nothing is hidden; otherwise `_hidden_entries`, compiled in place (no join: the record type, the
    record's id and the stamp are the rows' own), each sealed model's hidden rows a statement of its own
    (`Named`), so the log read inside another query keeps the seal's table names apart from it."""

    contains_aggregate = False

    def __init__(self, model, only=None):
        """`only`: the record types the rows it is asked about have (`about`); None for any."""
        super().__init__(output_field=models.BooleanField())
        self.model, self.only = model, only

    def __repr__(self):
        return f'HiddenEntries({self.model._meta.label})'

    def get_group_by_cols(self):
        return []

    def as_sql(self, compiler, connection):
        if sealing.who() is None:
            return 'FALSE', []
        found = sealing.reach()
        if not any(found.hidden.values()):
            return 'FALSE', []
        # Built once for the reads of a request (a page asks for its entries, their number, the people and the record types).
        condition = sealing.memo(('hidden entries', self.model, self.only, sealing.this_minute()),
                                 lambda: _hidden_entries(self.model, found, self.only))
        if condition is None:
            return 'FALSE', []
        where = condition.resolve_expression(compiler.query, allow_joins=False)
        sql, params = compiler.compile(where)
        # The hidden cells once for the whole condition, whatever the number of record types it asks of.
        return (sealing.cells_read_once(sql), params) if sql else ('FALSE', [])


class Named(models.Expression):
    """Whether the record an entry names (`entity_id`, text) is one of `rows`: looked up by its key for each entry asked about.
    As `entity_id IN (every hidden row, as text)` the newest fifty entries had the database list the hidden rows of every sealed
    model first, over a minute with ten years of records. OFFSET 0 keeps it a look-up: without it the database may choose that list
    again (it counts the entries of the log, not those of the page). An id that is none of the model's names no row, and two
    spellings of one id are two ids, as they were as text. `column`: a text column of `rows` to look in instead of the key.

    `rows` are compiled by a compiler of their own, so their table names are their own, and never resolved against the query the
    condition goes into. A seal's condition carries subqueries already resolved against the query they were built in (a cell's
    days against the row's day); resolved again inside a query that is itself a subquery of another (the activity log read in
    the users' query, core.accountmail.with_password_set), Django renamed its tables for the outer one and left a reference to a
    name no FROM gave ("missing FROM-clause entry for table W1", run 47282840959). core.sealing.HiddenRows and
    core.versions.HiddenVersions compile theirs the same way; core/tests_sealed_subqueries.py reads every sealed model inside
    other queries."""

    contains_aggregate = False

    def __init__(self, rows, column=None):
        super().__init__(output_field=models.BooleanField())
        self.rows, self.column, self.named = rows, column, models.F('entity_id')

    def __repr__(self):
        return f'Named({self.rows.model._meta.label})'

    def get_source_expressions(self):
        return [self.named]

    def set_source_expressions(self, expressions):
        (self.named,) = expressions

    def as_sql(self, compiler, connection):
        rows, params = self.rows.order_by().values(self.column or 'pk').query.sql_with_params()
        named, own = compiler.compile(self.named)
        if self.column is not None:
            return f'EXISTS (SELECT 1 FROM ({rows}) records(id) WHERE records.id = {named} OFFSET 0)', [*params, *own]
        kind = self.rows.model._meta.pk.rel_db_type(connection)
        return (f"EXISTS (SELECT 1 FROM ({rows}) records(id) WHERE records.id = CASE WHEN pg_input_is_valid({named}, '{kind}') "
                f'THEN {named}::{kind} END AND records.id::text = {named} OFFSET 0)', [*params, *own, *own, *own])


def _written(column):
    """The values the log has in `column` (one an index begins with), one look-up a value however long the log, once a request."""
    def read():
        table, name = connection.ops.quote_name(AuditLog._meta.db_table), connection.ops.quote_name(column)
        with connection.cursor() as cursor:
            cursor.execute(f'WITH RECURSIVE written(value) AS (SELECT min({name}) FROM {table} UNION ALL '
                           f'SELECT (SELECT min({name}) FROM {table} WHERE {name} > written.value) FROM written '
                           'WHERE written.value IS NOT NULL) SELECT value FROM written WHERE value IS NOT NULL')
            return tuple(value for (value,) in cursor.fetchall())
    return sealing.memo(('written', column), read)


def values_told(user, column):
    """The values of `column` (`entity_type`, `user_name`) of the entries `user` may read (`readable`), in order: each value the
    log holds is looked for among them until the first is found, so what only entries hidden from the person hold is not
    named, and three million entries are not read to name fifteen record types."""
    written = [value for value in _written(column) if column != 'entity_type' or value not in hidden_types(user)]
    entries, own = readable(user).order_by().values(column).query.sql_with_params()
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT written.value FROM unnest(%s::text[]) written(value) WHERE EXISTS (SELECT 1 FROM ({entries}) '
                       'entries(value) WHERE entries.value = written.value OFFSET 0) ORDER BY 1', [written, *own])
        return [value for (value,) in cursor.fetchall()]


def _hidden_entries(model, found, only=None):
    """The condition (a Q on `model`'s rows) of the rows about a record hidden from a person with the Reach `found`; the
    part of it that can hold for a row of the record types `only`, when they are given."""
    condition = None
    # Of the log only the record types it has an entry of: the seals of the other models say nothing about any entry, and the
    # database took seconds to plan them. A type whose first entry is written meanwhile is not judged by its record in this
    # request; its stamp, written with it, hides it (`_left_out`, which leaves no type out).
    kinds = _written('entity_type') if only is None and model is AuditLog else only
    for seal in sealing.registry():
        if not seal.filters or kinds is not None and not {*kinds} & {*entity_types(seal.model)}:
            continue
        # Every level of parents and children the seal follows (sealing.seal_depth): what an entry is about and the
        # records it hangs on, to the record sealed by its own cell (read when a person opens the log; the change token
        # reads the entries' stamps instead, `revision`).
        # An entry is hidden when its record is hidden for the record's part or for any part its entries hold
        # (`log_parts`: an experiment's entries hold its design and its places, review L6).
        for part in dict.fromkeys((seal.part, *seal.log_parts)):
            rows = sealing.hidden(seal, part, depth=sealing.seal_depth(seal.model), said=True)
            if rows is None:
                continue
            each = (models.Q(entity_type__in=entity_types(seal.model))
                    & models.Q(Named(sealing.unsealed(seal.model).filter(rows))))
            condition = each if condition is None else condition | each
    if model is AuditLog:
        # And those stamped, when they were written, with a work hidden from the person (`stamp`): an entry's text was
        # written once for everyone and may name what its record reached then (a transfer from an open tank into a
        # sealed one names both, while the operation itself stays visible with its open line).
        left_out = _left_out(found, only)
        if left_out is not None:
            left_out = left_out | _of_the_gone(left_out, only)
            condition = left_out if condition is None else condition | left_out
    return condition


def _of_the_gone(left_out, only=None):
    """The condition on the log's entries about a record that is no longer there, one of whose entries is `left_out` for
    its stamp (12b-G12): a planned task is removed for good when its recurring task changes, and with it went the row that
    hid the entry of its making, written before a trial was started over it and so without a stamp. Its last entry, the
    removal, is stamped with the trial: the others are hidden with it. Asked of the models that say their rows go while
    their log stays (`removed_for_good`): every other record with entries of its own is deleted softly, and still hides
    them itself. Asked of the entry read, by the log's index on type and record;
    nothing for a read of other record types (`only`)."""
    condition = models.Q(pk__in=[])
    for model in dict.fromkeys(_sealed_types().values()):
        if getattr(model, 'removed_for_good', False) and (only is None or {*only} & {*entity_types(model)}):
            theirs = models.Q(entity_type__in=entity_types(model))
            condition |= (theirs & ~models.Q(Named(sealing.unsealed(model)))
                          & models.Q(Named(sealing.unsealed(AuditLog).filter(left_out, theirs), 'entity_id')))
    return condition


@functools.cache
def _sealed_types():
    """{entity type: model} of every model whose rows a seal filters (core.sealing), by each name the log gives it."""
    return {entity_type: seal.model for seal in sealing.registry() if seal.filters
            for entity_type in entity_types(seal.model)}


# ---- what an entry names ----------------------------------------------------------------------------------------------
# An entry's text is written once for everyone, so it is hidden with every sealed record it names, before the change and after
# it (SEC-1). Two things are noted while the change is written, by the layer every writer goes through, so no caller has to
# think of it; `stamp` reads them:
# - the works the record lay in before (`before_a_save`: a task moved out of a sealed tank says "from X to T-01" when it lies
#   in T-01), noted by the save itself;
# - the sealed records whose names were said while the log's words were built (`source_language`): a sensor device or a piece
#   of equipment is sealed by nothing itself, and its entry says "Placed at: X".

class _Notes:
    """What one transaction noted. A change and its entry are written in one (above), and what another noted is not this
    one's."""

    def __init__(self, outer):
        self.outer = outer
        self.places = {}        # {(model label, pk): the works it lay in before a write of this transaction}
        self.heard = {}         # {(model, pk): the words it was named by} since the last entry was stamped
        self.named = {}         # {(model, pk): (those words, its works)} of the ones that lie in a work


_noted_now = contextvars.ContextVar('audit_noted', default=None)


def _notes():
    """The notes of the outermost transaction open now (a test's own does not count); None outside one. A function decorated
    with `transaction.atomic` has one block for all its calls, and so one set of notes: it hides more, never less."""
    outer = next((block for block in connection.atomic_blocks if not getattr(block, '_from_testcase', False)), None)
    if outer is None:
        return None
    notes = _noted_now.get()
    if notes is None or notes.outer is not outer:
        notes = _Notes(outer)
        _noted_now.set(notes)
    return notes


def _hear(record, words, pk=None):
    """A sealed record said its name while words of the log were built (core.sealing.hearing)."""
    pk = pk or record.pk
    notes = _notes() if pk is not None and words.strip() else None
    if notes is not None:
        notes.heard.setdefault((record._meta.concrete_model, str(pk)), set()).add(words)


def names(row, words):
    """`words`, which say `row` in the log, noted as naming the sealed records it links to, whichever way they say them (a
    list's row says its unit by the code alone: core.crud.RowList.summary). Returns the words."""
    for field in row._meta.concrete_fields:
        seal = sealing.seal_of(field.related_model) if field.is_relation else None
        if seal is not None and seal.filters and getattr(row, field.attname) is not None:
            _hear(field.related_model, words, getattr(row, field.attname))
    return words


def _named_works(notes, entries):
    """[(words, works)] of the sealed records named so far in this transaction that lie in a work (now, or before a write of
    it), read once for each when it is named; the entries' own records are left out: `stamp` asks for theirs."""
    own = {(_sealed_types().get(found.entity_type), found.entity_id) for found in entries}
    heard = {key: words for key, words in notes.heard.items() if key not in own}
    notes.heard = {}
    if heard:
        cells = sealing.any_cell()
        by_model = {}
        for model, pk in heard:
            by_model.setdefault(model, []).append(pk)
        for model, pks in by_model.items():
            plant = sealing.stamp_shows_overseer(model)
            works = sealing.works_of(model, sorted(pks), cells=cells) if cells or not plant else {}
            for pk in pks:
                found = {*works.get(pk, ()), *notes.places.get((model._meta.label, pk), ())}
                if found:
                    # A name of the trial's own design is nobody's who has any work hidden: an entry about plant is shown to a
                    # holder of Oversee (`_left_out`), a trial's science is not.
                    notes.named[(model, pk)] = (heard[(model, pk)], found, plant)
    return [found for key, found in notes.named.items() if key not in own]


def _plain_words(value):
    """The words of a logged value that every reader of the entry is shown; none of a `sealed` one, which is judged by itself
    for each reader (`said`), and the names a kept sentence holds (core.sentences)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return _plain_words([*value.get('with', {}).values()])
    if isinstance(value, (list, tuple)):
        return [words for each in value for words in _plain_words(each)]
    return []


def _names(text, words):
    return any(re.search(rf'(?<!\w){re.escape(each)}(?!\w)', text) for each in words if each in text)


def note_places(model, pks, places):
    """Notes the works the rows `pks` of `model` lie in as stored now, for the entries this transaction writes about them,
    and about a record sealed with them (a sensor channel with its bindings)."""
    works = {pk: found - {sealing.UNKNOWN} for pk, found in sealing.works_of(model, pks).items()}
    for pk, found in works.items():
        if found:
            places.setdefault((model._meta.label, pk), set()).update(found)
    if any(works.values()):
        for parent, link in sealing.sealed_with(model):
            for pk, owner in sealing.unsealed(model).filter(pk__in=list(works)).values_list('pk', link):
                if owner is not None:
                    places.setdefault((parent._meta.label, str(owner)), set()).update(works[str(pk)])


def before_a_save(sender, instance, raw=False, update_fields=None, **kwargs):
    """pre_save: a stored row about to be written with another place, day or parent (`sealing.places_of`) has the works it
    lies in noted first. One read of the row for a save that writes one of those columns, none for any other."""
    if raw or instance._state.adding:
        return
    fields = sealing.places_of(sender)
    written = {name: instance.__dict__[name] for name, field in fields.items()
               if name in instance.__dict__ and (update_fields is None or {name, field} & {*update_fields})}
    notes = _notes() if written else None
    if notes is None:
        return
    stored = sealing.unsealed(sender).filter(pk=instance.pk).values(*written).first()
    if stored is not None and stored != written:
        note_places(sender, [str(instance.pk)], notes.places)


def before_an_update(model, pks, names):
    """The same for a queryset's update of the fields `names`, which sends no signal: called by who writes one
    (core/tests_sealing.py names every place that updates a column a seal reads)."""
    fields = sealing.places_of(model)
    notes = _notes() if {*names} & {*fields, *fields.values()} else None
    if notes is not None:
        note_places(model, [str(pk) for pk in pks], notes.places)


def before_a_link(sender, instance, action, reverse, pk_set, **kwargs):
    """m2m_changed: a record sealed by the units it is linked to (a health event's, a treatment's), before one is taken away."""
    if action not in ('pre_remove', 'pre_clear'):
        return
    notes = _notes()
    if notes is None:
        return
    links = [field for field in sender._meta.get_fields() if field.many_to_one]
    ours = next(link for link in links if sender in sealing.linked_by(link.related_model))
    if not reverse:
        pks = [instance.pk]
    elif pk_set is not None:
        pks = list(pk_set)
    else:
        theirs = next(link for link in links if link is not ours)
        pks = list(sealing.unsealed(sender).filter(**{theirs.name: instance.pk}).values_list(ours.attname, flat=True))
    note_places(ours.related_model, [str(pk) for pk in pks], notes.places)


def before_a_delete(sender, instance, **kwargs):
    """pre_delete: a row another record is sealed with, gone for good."""
    notes = _notes()
    if notes is not None:
        note_places(sender, [str(instance.pk)], notes.places)


def watch_places():
    """Has the writes above noted, each of the models it is about alone, once every seal is declared (core.apps): a listener
    to every model's delete would make Django read each row of every bulk delete first."""
    for seal in sealing.registry():
        if not seal.filters:
            continue
        if sealing.places_of(seal.model):
            pre_save.connect(before_a_save, sender=seal.model, dispatch_uid='core.audit.before_a_save')
        if sealing.sealed_with(seal.model):
            pre_delete.connect(before_a_delete, sender=seal.model, dispatch_uid='core.audit.before_a_delete')
        for table in sealing.linked_by(seal.model):
            m2m_changed.connect(before_a_link, sender=table, dispatch_uid='core.audit.before_a_link')


def stamp(entries):
    """Gives each new entry the works of what it names: those its own record lies in now (core.sealing.works_of: its own
    work, its cells, its parents' and children's), read as the system in one statement per kind of record and level; those it
    lay in before this transaction wrote it (`before_a_save`); those of every other sealed record its words name
    (`_named_works`: the tank a device was placed at, the system a pump serves); and those its name may come from
    (core.sealing.named_from: an entry's label is plain text). AuditLog.save and the log's bulk_create call it, so every
    entry written through the ORM is stamped when it is made; the stamp never changes after (the log is append-only). An
    entry that names no sealed record keeps no work."""
    entries = [found for found in entries if not found.works]
    notes = _notes() if entries else None
    groups = {}
    for found in entries:
        groups.setdefault(_sealed_types().get(found.entity_type), []).append(found)
    named = _named_works(notes, entries) if notes is not None else []
    for model, group in groups.items():
        works = {} if model is None else sealing.works_of(model, sorted({found.entity_id for found in group}))
        if notes is not None and model is not None:
            for pk in works:
                works[pk] = {*works[pk], *notes.places.get((model._meta.label, pk), ())}
        sources = {} if model is None else sealing.named_from(model, set().union(*works.values()))
        for found in group:
            own = {*works.get(found.entity_id, ())}
            own.update(*(sources.get(work, ()) for work in [*own]))
            text = '\n'.join([found.entity_label, *_plain_words([*found.changes.values()])]) if named else ''
            for words, theirs, plant in named:
                if _names(text, words):
                    own.update(theirs if plant or model is not None else {*theirs, sealing.UNKNOWN})
            found.works = sorted(own)


def _farm_parts():
    """The parts the farm's own records are sealed with (its units and systems, their water, their fish): which of them a record
    named in an entry about plant has is not kept, so such an entry is for who reads them all."""
    return sorted({seal.part for seal in sealing.registry() if seal.filters and seal.cls == sealing.FACT})


def _left_out(reach, only=None):
    """The condition on the log's entries that a person with this Reach may not see: an entry about a record of a kind
    some seal filters, stamped with a work hidden from them for a part that record is sealed with (or with UNKNOWN when
    anything is hidden), unless they hold Oversee and the record is a farm fact all the way down; and an entry about any
    other record (a sensor device, a piece of equipment) that names a record of a work of whose farm facts any part is hidden
    from them (`_farm_parts`). None when nothing is hidden from them. `only`: for entries of those record types alone."""
    if not reach.hidden:
        return None
    by_works = {}
    for entity_type, model in _sealed_types().items():
        if only is not None and entity_type not in only:
            continue
        if reach.oversee and sealing.stamp_shows_overseer(model):
            continue
        works = set().union(*(reach.hidden.get(part, ()) for part in sealing.stamp_parts(model)))
        if works:
            by_works.setdefault(frozenset(works), []).append(entity_type)
    condition = None
    others = None if only is None else sorted({*only} - {*_sealed_types()})
    if others is None or others:
        works = [] if reach.oversee else sorted(set().union(*(reach.hidden.get(part, ()) for part in _farm_parts())))
        condition = models.Q(works__overlap=[*works, sealing.UNKNOWN]) & (
            ~models.Q(entity_type__in=sorted(_sealed_types())) if others is None else models.Q(entity_type__in=others))
    for works, types in by_works.items():
        each = models.Q(entity_type__in=sorted(types), works__overlap=sorted(works) + [sealing.UNKNOWN])
        condition = each if condition is None else condition | each
    return condition


@contextmanager
def source_language():
    """Text built inside this block comes out as the msgids themselves, ready to be stored. A sealed record that says its name
    in it is noted for the entry the words go into (`stamp`)."""
    with translation.override(settings.LANGUAGE_CODE), sealing.hearing(_hear):
        yield


def english(text):
    with source_language():
        return str(sentences.again(text.made_of) if isinstance(text, Sentence) else text)


def in_english(name_of):
    """Marks a function that says how the log names a record: its words are made in English whoever's request it runs in. A
    choice's `get_…_display()`, a sampling point's or an event's own name are in the language in force the moment they are
    read, so `english()` around them came too late: a count recorded by a Turkish reader was kept as "Sayım · TS-01".
    core/tests_log_names.py holds every name given to an entry to it."""
    @functools.wraps(name_of)
    def named(*args, **kwargs):
        with source_language():
            return name_of(*args, **kwargs)
    named.in_english = True
    return named


def message(text):
    """An enumerated value (a choice, yes/no): stored as its msgid, with its context when the label has one, and shown
    translated (`in_words`). Only these are translated, so a site that happens to be called "Pond" keeps its name in every
    language. Give it the label itself (`Status.CLOSED.label`, or `choice` for a record's field), never the words of
    `get_…_display()`: they have lost their context, and one English word is two in Norwegian. A sentence of parts
    (core.sentences) is stored as what it is made of, this same form with its values."""
    if isinstance(text, Sentence):
        return text.made_of
    context = context_of(text)
    return {'msgid': english(text), **({'context': context} if context else {})}


def in_words(value):
    """A stored `message` in the active language: with the context it was stored with, or as the plain word where it has none
    (an entry written before the context was kept). `of` says what it is a value of (`private`)."""
    words, what = sentences.again(value), value.get('of')
    return f'{gettext(what)}: {words}' if what else words


@functools.cache
def _logged_fields():
    """{(kind of record, label): (the label as it is translated, its field)}: what the keys of the log's entries name. An
    entry's keys are plain English words that others search it by; the field behind one is found here when it is shown:
    how its name is written (a site's "State" is a county, not a status; "pH" keeps its small p) and what its values are
    (`spoken`). A tab's own labels (Meta.labels) beside the fields' names."""
    from .crud import Resource      # core.crud writes the log
    found = {}
    with source_language():
        for model in apps.get_models():
            for field in (*model._meta.fields, *model._meta.many_to_many):
                found.setdefault((str(model._meta.verbose_name), capfirst(str(field.verbose_name))), (field.verbose_name, field))
        for tab in Resource.registry:
            labels = getattr(getattr(tab.form_class, 'Meta', None), 'labels', None) or {}
            for field in (*tab.model._meta.fields, *tab.model._meta.many_to_many):
                if field.name in labels:
                    found.setdefault((tab.entity_type(), str(labels[field.name])), (labels[field.name], field))
    return found


# What a label calls its unit, in brackets at its end: "Feed given (kg)".
_UNIT_OF_A_LABEL = re.compile(r'\(([^()]+)\)$')


def _holds(field):
    """What the values of a field are, for the one who reads them in the log: a 'number' with decimals, a 'day' (or a
    moment), a 'time' of the day, or 'words' (whatever is shown as it is stored)."""
    field = getattr(field, 'output_field', field)
    return ('number' if isinstance(field, (models.DecimalField, models.FloatField)) else
            'day' if isinstance(field, models.DateField) else 'time' if isinstance(field, models.TimeField) else 'words')


@functools.cache
def _logged_labels():
    """({label: {what the fields of that name hold}}, {the units the names of number fields end in}): what the label alone
    says of a value whose field is another record's (a harvest's place, written on its operation) or gone (renamed or
    removed since the entry was written)."""
    kinds, units = {}, set()
    for (_kind, label), (_words, field) in _logged_fields().items():
        kinds.setdefault(label, set()).add(_holds(field))
        if _holds(field) == 'number' and (unit := _UNIT_OF_A_LABEL.search(label)):
            units.add(unit[1])
    return kinds, units


def field_of(entity_type, label):
    """The field behind a label of an entry; None where no field has it (a value a service words itself, a field gone since)."""
    return _logged_fields().get((entity_type, label), (None, None))[1]


def label_in_words(entity_type, label):
    """The name of a changed value in the active language: its field's own name, or the plain word where no field has it
    (a value a service words itself, a field gone since)."""
    words, _field = _logged_fields().get((entity_type, label), (None, None))
    if words is None:
        return gettext(label)
    words = str(words) if isinstance(words, Promise) else gettext(words)
    return words if words[1:2].isupper() else capfirst(words)         # pH, not PH


@functools.cache
def _kind_of(model):
    return entity_type_of(model)


def spoken(entity_type, label, value):
    """A stored value of an entry in the active language. The field behind its label decides: a decimal number is said as the
    field's pages say it (12.000 is 12 kg: with a point it read as twelve thousand in Turkish), a date or moment
    dd.mm.yyyy, a record the product names by that name's own rule; a text is as the person typed it, whatever it looks like
    (a serial number 12.000, a reason "1.250 kg, 2026-11-11"). Without a field, what core.logwords says of the label: the
    product's own lines are turned where the product wrote a date or a number, a person's words never. A field gone since is
    judged by its label (a name all other records' fields of which hold a number or a date, or one that ends in a unit of
    such a number: "(kg)"), and what nobody knows is as it is stored."""
    _words, field = _logged_fields().get((entity_type, label), (None, None))
    kinds, units = _logged_labels()
    if field is not None and field.many_to_many:        # its list's own lines, or the names of others: no one value of a field
        field = None
    if field is not None and field.related_model is not None:
        return logwords.name(_kind_of(field.related_model), value)
    if field is None and logwords.is_decided(entity_type, label):
        return logwords.value(entity_type, label, value)
    if field is not None:
        holds = {_holds(field)}
    else:
        unit = _UNIT_OF_A_LABEL.search(label)
        holds = kinds.get(label) or {'number' if unit and unit[1] in units else 'words'}
    if holds == {'number'}:
        return logwords.number(value, getattr(field, 'said_at', 0))
    if holds == {'time'}:
        return logwords.clock(value)
    return logwords.day(value) if holds == {'day'} else value


def decided(found):
    """`found`, an entry about to be written, once it is known who wrote the words in it (core.logwords): a label with no
    field behind it that no list names, or a name with a date in it of a kind of record nobody said the product names,
    warns, and fails every test run. So a new label is decided where it is written: it never falls among the product's
    sentences, or among a person's, by chance."""
    fields, (kinds, _units) = _logged_fields(), _logged_labels()
    for label in found.changes:
        if not ((found.entity_type, label) in fields or len(kinds.get(label, ())) == 1
                or logwords.is_decided(found.entity_type, label)):
            warnings.warn(f'The activity log is written under "{label}" ({found.entity_type}) and nobody has said who writes its '
                          'values: name the label in core/logwords.py.', logwords.Undecided, stacklevel=2)
    if logwords.is_named_by_nobody(found.entity_type, found.entity_label):
        warnings.warn(f'The name of a {found.entity_type} in the activity log holds a date or an amount, "{found.entity_label}", and '
                      'nobody has said where: see NAMES in core/logwords.py.', logwords.Undecided, stacklevel=2)
    return found


def _display(instance, field):
    if isinstance(field, models.ForeignKey):
        value = getattr(instance, field.name)
        return None if value is None else str(value)
    if isinstance(field, models.ManyToManyField):
        return ', '.join(sorted(str(item) for item in getattr(instance, field.name).all())) or None
    value = getattr(instance, field.attname)
    if isinstance(field, ArrayField) and field.base_field.choices:
        # Several choices (what a supplier supplies): each stored as its msgid, shown translated.
        labels = dict(field.base_field.flatchoices)
        return [message(labels.get(item, item)) for item in value or []] or None
    if isinstance(field, models.BooleanField):
        return message(_('Yes') if value else _('No'))
    if field.choices and value not in (None, ''):
        return message(dict(field.flatchoices).get(value, value))      # the label, lazy: it knows its context
    if value in (None, ''):
        return None
    if isinstance(field, models.DecimalField):
        # The same amount must read the same whether it came from a form (100) or the database (100.00).
        return f'{value:.{field.decimal_places}f}'
    return str(value)


def choice(instance, name):
    """The value of a record's enumerated field `name` as the log keeps it (`message`), None when it is empty."""
    return _display(instance, instance._meta.get_field(name))


def digest_key():
    """The key of the log's digests: its own (settings.AUDIT_DIGEST_KEY, DJANGO_AUDIT_DIGEST_KEY in the environment),
    the server's secret key when it has none. Its own, so that the secret key can be rotated (everyone is signed out)
    without the digests changing, and the digests' key rotated (every digest written before stops comparing with
    anything: the link to the old values is cut) without signing anyone out."""
    return settings.AUDIT_DIGEST_KEY or settings.SECRET_KEY


def digest(text):
    """The short keyed digest the log keeps of a private value instead of the value: eight hex digits of an HMAC-SHA256
    under `digest_key`. This is pseudonymisation, not erasure. Equal values give equal digests, so the log shows that
    a value changed; two equal digests say "probably the same value" (32 bits: sure enough for one change, not across
    a whole log). Whoever holds the key and the log can test a guess, and so recover a short value such as a phone
    number by trying them all; without the key that cannot be done from the stored rows, and no page prints a digest
    (AuditLog.shown_changes; the database viewer masks the log's `changes`), so nobody tests a guess through the
    application either: a digest is read only with direct access to the database. The one digest of the log:
    whatever keeps a private value out of it calls this."""
    return hmac.new(digest_key().encode(), str(text).encode(), hashlib.sha256).hexdigest()[:8]


def private(text, of=None):
    """How the log keeps a private value (a person's own words, a contact's e-mail or phone): the enumerated value
    "Private text" with its `digest`, never the text. A page shows "Private text"; replacing one value by another is
    still a change the log shows ("Private text" to "Private text") without saying anything about what they say.
    `of` names what the value is when it stands among others (a contact's "Email" in the contact list): a msgid, shown
    as "Email: Private text". The digest is stored for comparing rows and is printed on no page
    (AuditLog.shown_changes): whoever could read it beside a value they typed themselves could test a guess."""
    value = {**message(_('Private text')), 'rev': digest(text)}
    return {**value, 'of': english(of)} if of else value


_kept_private = private       # `snapshot` takes the private field names under the function's own name


# The key of a value that names records some readers may not see (`sealed`).
SEALED = 'sealed'


def sealed(say):
    """THE stored form of words that may name records of a confidential cell (core-fixes-6a-2 B1, 12c-G2: the withdrawal
    and fast warnings a person went on past, which name a course, a feeding, a unit or a harvest): `say()` builds them,
    in English, and is called twice. First as the person of the moment: what they were shown, the records the words name
    noted as it goes (core.sealing.naming: every word said through the seal names its record, whoever is looking). Then
    as nobody (core.sealing.as_nobody): the words anybody may read, with no course, unit or harvest of a cell in them.
    Stored as {'sealed': [[model label, pk], ...], 'words': the first, 'else': the second}, and shown when it is read
    (`said`): the first to a reader who may read every record named, the second to anyone else. Words derived as the
    writer saw them were stored plain before, and read by everyone the entry is shown to (REVIEW-1 of core-fixes-6a, M2)."""
    with source_language():
        with sealing.naming() as named:
            words = say()
        with sealing.as_nobody():
            neutral = say()
    found = set()
    for (label, field), values in named.items():
        if field != 'pk':                     # a code said: its rows, as stored (the seal's own read of what was named)
            values = sealing.unsealed(apps.get_model(label)).filter(**{f'{field}__in': sorted(values)}).values_list(
                'pk', flat=True)
        found |= {(label, str(pk)) for pk in values}
    return {SEALED: [list(pair) for pair in sorted(found)], 'words': words, 'else': neutral}


def said_by_nobody(say):
    """`say()` in English as nobody reads it (core.sealing.as_nobody): what a row kept beside a `sealed` entry stores of
    the same words (an acknowledgement's reason), naming no record of a cell; the entry keeps what the person was
    shown."""
    with source_language(), sealing.as_nobody():
        return say()


def said(value):
    """A `sealed` value's words for whoever is looking now: its writer's words when nothing it named is hidden from them
    (core.sealing.hidden_among of each model's rows, kept for the request: a page of entries pays one statement a model
    and record), else the words anybody may read. A record named as UNKNOWN (an entry of before whose records could not
    be found: farm 0066) is hidden from whoever has any work hidden."""
    if sealing.who() is None or not value[SEALED]:
        return value['words']
    if not any(sealing.reach().hidden.values()):
        return value['words']
    asked = {}
    for label, pk in value[SEALED]:
        if label == sealing.UNKNOWN:
            return value['else']
        asked.setdefault(label, set()).add(pk)
    for label, ids in asked.items():
        known = sealing.memo(('log values hidden', label), dict)        # {id: hidden}, this request
        missing = ids - known.keys()
        if missing:
            found = {str(pk) for pk in sealing.hidden_among(apps.get_model(label), missing)}
            known.update({pk: pk in found for pk in missing})
        if any(known[pk] for pk in ids):
            return value['else']
    return value['words']


def snapshot(instance, field_names, labels=None, private=()):
    """{field label: display value} for the given fields, None for empty values. Labels come from
    `labels` (e.g. a form's Meta.labels) and default to the model field's verbose name. A `private` field
    (a person's own words, Resource.private_fields) shows as the enumerated value "Private text" when it
    is filled and never as its text: the log says that it was set or cleared, not what it says."""
    labels = labels or {}
    result = {}
    for name in field_names:
        field = instance._meta.get_field(name)
        value = _display(instance, field)
        if name in private and value is not None:
            value = _kept_private(value)
        result[str(labels.get(name, capfirst(field.verbose_name)))] = value
    return result


def diff(before, after):
    """{label: [old, new]} for the labels whose value changed between two snapshots. A label only in
    `before` (a specification of the type a piece of equipment no longer has) changes to None."""
    changes = {label: [before.get(label), value] for label, value in after.items() if before.get(label) != value}
    changes.update({label: [value, None] for label, value in before.items() if label not in after and value is not None})
    return changes


def entity_type_of(model):
    """How the activity log names a kind of record (its English name, shown translated); the one
    definition for writing and searching it."""
    return english(model._meta.verbose_name)


LABEL_LENGTH = AuditLog._meta.get_field('entity_label').max_length


def bounded(label):
    """A label that fits the log's column: longer ones are cut, with an ellipsis (a record's own label is written to be short
    and findable, a stock operation's shortens the units it lists first; this is what stops any other from failing the write)."""
    return label if len(label) <= LABEL_LENGTH else label[:LABEL_LENGTH - 1] + '…'


LATE_COMMIT = timedelta(minutes=5)


def revision():
    """A token that changes whenever the log gets a row: the newest entry's time and how many entries lie in the five
    minutes up to it. Every change to a farm record writes its entry in the same transaction (this module), so a
    page that shows records can ask "did anything change?" in two indexed queries (`created_at`) instead of
    reading them. The count catches an entry committed late with a stamp earlier than the newest one (the stamp is
    taken when the row is made, the row appears when its transaction commits). Read it BEFORE the data it stands
    for: a change that lands between the two reads then makes the next read differ, never the other way round."""
    # Only the entries whoever is looking may read: a change to a record of work hidden from them never moves their
    # token, so its timing tells them nothing (review F8). Read from the works each entry was stamped with when it was
    # written (`stamp`) and what the person reads (core.sealing.reach, one statement a request): two indexed queries
    # still, the seal itself is never read here. A person from whom nothing is hidden reads the plain log.
    entries = AuditLog._base_manager.all()            # the stamps, never the seal: `_left_out` below
    left_out = _left_out(sealing.reach())
    if left_out is not None:
        entries = entries.exclude(left_out)
    newest = entries.aggregate(newest=Max('created_at'))['newest']
    if newest is None:
        return '0'
    recent = entries.filter(created_at__gte=newest - LATE_COMMIT, created_at__lte=newest).count()
    return f'{newest.isoformat()}/{recent}'


def record(user, action, instance, changes=None, entity_type=None, label=None, severity=AuditLog.Severity.NORMAL):
    """One entry. `severity` critical marks someone going on past a warning that protects fish or food
    (farm/handling): the activity log shows it apart and the later alarms read it."""
    found = entry(user, action, instance, changes, entity_type, label, severity)
    found.save()
    return found


def created(user, instance, values, **kwargs):
    """The entry of a new record with its non-empty values (a snapshot), not saved yet: for a writer that logs many
    records in one statement (AuditLog.objects.bulk_create, the alarms' pass)."""
    changes = {label: [None, value] for label, value in values.items() if value is not None}
    return entry(user, AuditLog.Action.CREATE, instance, changes, **kwargs)


def entry(user, action, instance, changes=None, entity_type=None, label=None, severity=AuditLog.Severity.NORMAL):
    """One entry as `record` writes it, not saved yet."""
    return decided(AuditLog(
        user=user if user and user.is_authenticated else None,
        user_name=user.get_username() if user and user.is_authenticated else 'system',
        action=action,
        entity_type=english(entity_type or entity_type_of(type(instance))),
        entity_id=str(instance.pk),
        # The record's name as English at rest like everything else: a name built from choices (a water limit's
        # parameter, a plan's kind) would otherwise be stored in the language of the person making the change.
        entity_label=bounded(label or english(instance)),
        changes=changes or {},
        severity=severity,
    ))


def record_create(user, instance, values, **kwargs):
    """Logs a new record with its non-empty values (a snapshot)."""
    found = created(user, instance, values, **kwargs)
    found.save()
    return found


def record_update(user, instance, before, after, **kwargs):
    """Logs what differs between two snapshots; logs nothing when nothing changed."""
    changes = diff(before, after)
    if changes:
        return record(user, AuditLog.Action.UPDATE, instance, changes, **kwargs)
    return None


def record_delete(user, instance, changes=None, **kwargs):
    return record(user, AuditLog.Action.DELETE, instance, changes, **kwargs)


# The words a data migration writes into the log (core/migrations/_private.py: the record type of the conversion's own
# row, the labels of its counts, what a contact's unsure part is called). The catalogs are not read from migrations,
# so they are marked here; core/tests_private_log.py holds the two lists together.
MIGRATION_WORDS = (
    gettext_noop('activity log'), gettext_noop('Entries converted'), gettext_noop('Values made private'),
    gettext_noop('Contact e-mails and phones made private, the contact kept'),
    gettext_noop('Roles made private with a phone they could not be told apart from'),
    gettext_noop('Contact lists made private whole'),
    gettext_noop('Entries whose contact list was made private whole'), gettext_noop('Role or phone'),
    # the label of the row the erasure procedure writes on a task (docs/erasure.md, step 6): not 'Note', which is
    # a private label of a task and would read as a plain value left behind (core.W004)
    gettext_noop('Erased on request'),
)
