"""Deleting a record that other records point at, as the links between them say.

Records are soft-deleted, so the database's own `on_delete` never runs. Instead of writing the
consequences per tab, this reads each link's `on_delete` and applies it to live records:

- CASCADE   the records that point at it are deleted with it, and so on down;
- SET_NULL  they stay, but lose the link (e.g. a deleted production department's systems); the delete keeps what
  they pointed at (DetachedLink) and its restore puts each back that is still free and allowed (`restore`);
- PROTECT / RESTRICT  they block the delete until they are dealt with;
- DO_NOTHING  they stay as they are, still pointing at it: history that outlives the record without
  holding it back (a deleted unit's feeding records and its sampling points, as its stock lines), shown again
  with it when it is restored. The database's own foreign key still refuses a hard delete. What they keep in
  turn is kept too (a unit's points keep their water samples). The
  confirmation counts them, each record once whatever links it, and says what becomes of them
  (the model's `kept_note`). Records that point at it this way but are only a plan, not history (a
  recurring task's planned tasks nobody has touched), are deleted with it all the same: their model
  says which (`AuditedModel.deleted_with`).

Records linked to it through a many-to-many link (the equipment serving a system) keep the link row:
the link only stops counting while the record is deleted, so restoring it brings the link back. The
confirmation lists them; nothing about them changes, so nothing is logged for them.

A model adds conditions that are not links by overriding `delete_blockers()` (fish still in a
tank). One plan serves both the confirmation (what will be affected) and the delete itself, and
every record it touches gets its own activity-log row, written in English like every audit row
(core.audit). Every record the delete takes along is stamped with the delete's moment, so a restore brings
back the record and what that delete took along (`restore`), never what was deleted on its own before.
"""
import contextvars
import copy
import functools
from contextlib import contextmanager
from dataclasses import dataclass, field
from operator import or_

from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext

from . import atomic, audit, sealing
from .models import AuditedModel, AuditLog, DetachedLink, trigger_said, violated_constraint
from .text import capfirst, lower

# LOCK ORDER. The one order every write takes its locks on the farm's structure in: the fish first (batches, then
# units: the stock operations, the withdrawal guard's lock_fish), then the place going up (production departments, then
# sites: a unit's save, Tank._lock_place). A delete and a restore lock the records they take along the deepest first
# and what they delete or restore last; a record is never locked after one above it. Two writes that both follow it
# wait for each other; the database still fails one of a cycle no write can foresee (core.middleware.
# CrossedWritesMiddleware says "try again"). A record made, moved or brought back under others locks those the same way
# (`lock_parents`), so it never stays live under one whose delete was under way.


@dataclass
class DeletePlan:
    obj: AuditedModel
    blockers: list = field(default_factory=list)
    cascade: list = field(default_factory=list)   # deleted with obj; parents before their children
    detach: list = field(default_factory=list)    # (record, link) pairs whose link is cleared
    unlinked: list = field(default_factory=list)  # records linked many-to-many, whose link stops counting
    # What keeps its link, model by model: of a model that others hang on in turn the pks of its records (`kept_records`), of
    # every other the links they are found by ({model: {link: the pks it points at}}), counted by the database (`kept`:
    # {model: how many the person may see}, each record once). A unit's years of feedings are a number on the page.
    kept_records: dict = field(default_factory=dict)
    kept_links: dict = field(default_factory=dict)
    kept: dict = field(default_factory=dict)
    kept_hidden: int = 0                          # how many of the kept the person may not see
    # (model, pk) of a record the plan takes along, or (model, pk, link) of one it detaches -> (the link it hangs by,
    # (model, pk) of what it points at)
    via: dict = field(default_factory=dict)
    hidden: set = field(default_factory=set)      # (model, pk) of the records the person may not see (core.sealing)

    @property
    def restricted(self):
        """How many records the delete reaches that the person may not see: never named, and never said as a count
        (the page says only that there are some)."""
        return len(self.hidden) + self.kept_hidden

    def shown(self, record):
        return (type(record), record.pk) not in self.hidden

    @property
    def can_delete(self):
        return not self.blockers

    @staticmethod
    def _by_model(items, record_of=lambda item: item):
        groups = {}
        for item in items:
            record = record_of(item)
            groups.setdefault(type(record), []).append(item)
        return groups

    def deleted_groups(self):
        """[{'label': 'Systems', 'records': [...]}] for the confirmation."""
        return [
            {'label': capfirst(model._meta.verbose_name_plural), 'records': records}
            for model, records in self._by_model([record for record in self.cascade if self.shown(record)]).items()
        ]

    def detached_groups(self):
        """[{'label': 'Production departments', 'link': 'site', 'records': [...]}]: kept, but losing their link."""
        groups = []
        shown = [pair for pair in self.detach if self.shown(pair[0])]
        for model, pairs in self._by_model(shown, record_of=lambda pair: pair[0]).items():
            for link in dict.fromkeys(link for _record, link in pairs):
                groups.append({
                    'label': capfirst(model._meta.verbose_name_plural),
                    'link': lower(model._meta.get_field(link).verbose_name),
                    'records': [record for record, name in pairs if name == link],
                })
        return groups

    def kept_groups(self):
        """[{'label': 'Water samples', 'count': 120, 'note': ...}]: kept as they are; the note says what
        becomes of them while it is deleted (the model's `kept_note`)."""
        return [{'label': capfirst(model._meta.verbose_name_plural), 'count': count, 'note': model.kept_note}
                for model, count in self.kept.items()]

    def unlinked_groups(self):
        """[{'label': 'Equipment', 'records': [...]}]: linked to a deleted record, keeping the link row."""
        return [
            {'label': capfirst(model._meta.verbose_name_plural), 'records': records}
            for model, records in self._by_model([record for record in self.unlinked if self.shown(record)]).items()
        ]


# Who asks for the plan of the moment (core.sealing.capture before it is collected as the system): the blockers count
# what they may see (`held`).
_PERSON = contextvars.ContextVar('softdelete_person', default=None)


# What the plan of the moment has asked already (`once`; None: no plan is being collected).
_ASKED = contextvars.ContextVar('softdelete_asked', default=None)


def once(key, compute):
    """`compute()`, asked once a plan: a site's plan asks each of its systems and units the same question of the whole farm
    (which fish a withdrawal holds now). A plan only reads, so its first answer holds for the whole of it; the next plan
    asks again (the one carried out is not the one the confirmation showed). Outside a plan nothing is kept."""
    asked = _ASKED.get()
    if asked is None:
        return compute()
    if key not in asked:
        asked[key] = compute()
    return asked[key]


def plan_delete(obj):
    """What deleting `obj` would do, without doing it. Collected as the system (a delete reaches every record its links
    reach), then shown as the person: what they may not see is never named nor counted (the page says only that there
    is some), a delete that reaches it is refused to them, and a delete it holds is refused all the same, said with what
    the person may see (`held`; M1 of REVIEW-1 of core-fixes-3: "13 weighings name it" where the list said 12)."""
    plan = DeletePlan(obj)
    person, asked = _PERSON.set(sealing.capture()), _ASKED.set({})
    try:
        with sealing.system('the delete plan'):
            _collect(obj, plan, {(type(obj), obj.pk)})
    finally:
        _PERSON.reset(person)
        _ASKED.reset(asked)
    deleted = {(type(record), record.pk) for record in plan.cascade}
    plan.detach = [(record, link) for record, link in plan.detach if (type(record), record.pk) not in deleted]
    plan.unlinked = list({(type(record), record.pk): record for record in plan.unlinked
                          if (type(record), record.pk) not in deleted}.values())
    _count_kept(plan, deleted)
    _hide(plan)
    plan.blockers = list(dict.fromkeys(plan.blockers))     # a sentence once: `held` and `_hide` may both say one
    return plan


def _count_kept(plan, deleted):
    """Counts what keeps its link (`DeletePlan.kept`): as the system, and of a sealed model as the person looking. What the
    delete takes along by another link is not kept."""
    found = {model: models.Q(pk__in=pks) for model, pks in plan.kept_records.items()}
    for model, links in plan.kept_links.items():
        found[model] = functools.reduce(or_, (models.Q(**{f'{link}__in': pks}) for link, pks in links.items()))
    for model, asked in found.items():
        rows = model.objects.filter(asked).exclude(pk__in=[pk for kind, pk in deleted if kind is model]).order_by()
        with sealing.system('the delete plan'):
            every = rows.all().count()
        seen = rows.all().count() if every and sealing.seal_of(model) else every
        if seen:
            plan.kept[model] = seen
        plan.kept_hidden += every - seen


def _hide(plan):
    """Marks the records the viewer of the moment may not see, and refuses a delete that would change one of them."""
    reached = {}
    for record in [*plan.cascade, *(record for record, _link in plan.detach), *plan.unlinked]:
        reached.setdefault(type(record), set()).add(record.pk)
    for model, pks in reached.items():
        seen = set(model._default_manager.filter(pk__in=pks).values_list('pk', flat=True)) \
            if sealing.seal_of(model) else pks
        plan.hidden.update((model, pk) for pk in pks if pk not in seen)
    changed = {(type(record), record.pk) for record in [*plan.cascade, *(record for record, _link in plan.detach)]}
    if changed & plan.hidden:
        plan.blockers.append(reaches_hidden())


def held(rows, said):
    """The blocker of the live records of `rows` (a queryset) that hold a record against its delete, or None. Whether
    they hold it is read as the system (the plan is: a record the person may not see holds it all the same, so the
    outcome never turns on what they may see); how many is said as they may see them (`said(count)`), and when they may
    see none of those that hold it, with no number (`reaches_hidden`): a count would say how much hidden work lies
    there (review F8). Outside a plan (a restore, the withdrawal gate) every record is counted."""
    every = rows.count()
    if not every:
        return None
    person = _PERSON.get()
    if not sealing.is_person(person):
        return said(every)
    with sealing.restore(person):
        seen = rows.all().count()
    return said(seen) if seen else reaches_hidden()


def reaches_hidden():
    """Why a delete, or a restore, that would change records the person may not see is refused to them: never which,
    never how many (review F8: a count would say how much of a confidential experiment lies there)."""
    return _('It reaches records you may not see: ask the experiment’s lead, who may see them.')


def _cascade(children, plan, seen, link, parent):
    for child in children:
        key = (type(child), child.pk)
        if key not in seen:
            seen.add(key)
            plan.cascade.append(child)
            plan.via[key] = (link, (type(parent), parent.pk))
            _collect(child, plan, seen)


def _named(rows):
    """The rows with what their names are read from (`AuditedModel.named_by`)."""
    return rows.select_related(*rows.model.named_by) if rows.model.named_by else rows


def _collect(obj, plan, seen):
    plan.blockers.extend(obj.delete_blockers())
    for relation in obj._meta.related_objects:
        model = relation.related_model
        if relation.many_to_many and issubclass(model, AuditedModel):
            plan.unlinked.extend(_named(model.objects.filter(**{relation.field.name: obj})))
            continue
        # Only links from other farm records; plain rows (a site's contacts) stay with their parent.
        if not relation.one_to_many or not issubclass(model, AuditedModel):
            continue
        link = relation.field.name
        action = relation.on_delete
        if action is models.DO_NOTHING:
            planned = list(model.deleted_with(link, obj))
            _cascade(planned, plan, seen, link, obj)
            _keep(model, link, {obj.pk}, plan)
            continue
        rows = model.objects.filter(**{link: obj})
        if action in (models.PROTECT, models.RESTRICT):
            blocker = held(rows, lambda count: protected(model, count))        # counted, not read: a feed's years of feedings
            plan.blockers += [blocker] if blocker else []
            continue
        children = list(_named(rows))
        if not children:
            continue
        if action is models.CASCADE:
            _cascade(children, plan, seen, link, obj)
        elif action is models.SET_NULL:
            plan.detach.extend((child, link) for child in children)
            plan.via.update({(type(child), child.pk, link): (link, (type(obj), obj.pk)) for child in children})


def _keepers(model):
    """[(model, link)] of the records that keep their link to one of `model` when it is deleted."""
    return [(relation.related_model, relation.field.name) for relation in model._meta.related_objects
            if relation.one_to_many and issubclass(relation.related_model, AuditedModel)
            and relation.on_delete is models.DO_NOTHING]


def _keep(model, link, pks, plan):
    """Notes the records of `model` that point by `link` at these pks as kept, and what they keep in turn: a deleted unit
    keeps its sampling points and they their water samples. Only the records that others hang on are read."""
    below = _keepers(model)
    if not below:
        plan.kept_links.setdefault(model, {}).setdefault(link, set()).update(pks)
        return
    new = (set(model.objects.filter(**{f'{link}__in': pks}).values_list('pk', flat=True))
           - plan.kept_records.get(model, set()))
    if new:
        plan.kept_records.setdefault(model, set()).update(new)
        for child, name in below:
            _keep(child, name, new, plan)


def protected(model, count):
    """Why a delete is blocked by `count` live records of `model` that point at it with PROTECT. A model
    whose PROTECT links come from records the plan does not follow (a plain row such as a harvest's record)
    says it in its own delete_blockers() with this sentence."""
    # Translators: %(name)s is the kind of record in the singular, %(plural)s in the plural.
    return ngettext('%(count)d %(name)s still belongs to it.', '%(count)d %(plural)s still belong to it.',
                    count) % {'count': count, 'name': model._meta.verbose_name,
                              'plural': model._meta.verbose_name_plural}


def execute(plan, user):
    """Carries the plan out, inside the caller's transaction, one log row per affected record. Every record it deletes
    is stamped with one moment, the delete's (AuditedModel.mark_deleted): a restore brings back what it took along.

    The plan was read before, unlocked (it is the confirmation's too), so the records it takes along or detaches are
    locked now and taken only as they still are (cross review F2): one moved to another parent meanwhile stays where
    it went, with what hangs under it, and one deleted on its own meanwhile keeps its own moment."""
    atomic.required('core.softdelete.execute')
    moment = timezone.now()
    rows = lock_along(plan)
    gone = {(type(plan.obj), plan.obj.pk)}
    taken = []
    for record in plan.cascade:                        # parents before their children
        key = (type(record), record.pk)
        if _still_under(rows.get(key), *plan.via[key], gone):
            gone.add(key)
            taken.append(rows[key])
    with audit.source_language():
        for record, link in plan.detach:
            key = (type(record), record.pk)
            row = rows.get(key)
            if key in gone or not _still_under(row, *plan.via[(*key, link)], gone):
                continue
            label = capfirst(record._meta.get_field(link).verbose_name)
            before = str(getattr(row, link))
            row.detach(link, user)
            audit.record(user, AuditLog.Action.UPDATE, row, {str(label): [before, None]})
            # kept for the restore of this delete, which puts it back (`restore`, `_relink`)
            target_model, target_pk = plan.via[(*key, link)][1]
            DetachedLink.objects.create(entity_type=row._meta.label_lower, entity_id=str(row.pk), link=link,
                                        target_type=target_model._meta.label_lower, target_id=str(target_pk),
                                        deleted_at=moment)
        for record in reversed(taken):
            record.mark_deleted(user, moment)
            audit.record_delete(user, record)
        plan.obj.mark_deleted(user, moment)
        audit.record_delete(user, plan.obj)


def lock_along(plan):
    """Locks what the plan takes along or detaches, the deepest first, before what it deletes is locked (the delete view
    calls it first; execute again, a no-op then). One lock order for the farm's structure (LOCK ORDER above): from
    the fish and the leaves up to the site, so a unit's save (unit, department, site) and a delete (units, department)
    wait for each other instead of deadlocking (the merge review's finding 1). Returns {(model, pk): row}."""
    return _locked([*reversed(plan.cascade), *(record for record, _link in plan.detach)])


def _locked(records):
    """{(model, pk): row} of the records as they are now, each locked for the caller's transaction, model by model in
    the order the records come (the deepest first: LOCK ORDER above), each model's in primary-key order (a record
    deleted meanwhile is there too, marked so)."""
    return _locked_keys((type(record), record.pk) for record in records)


def _locked_keys(keys):
    """`_locked` of the records named by (model, pk)."""
    pks = {}
    for model, pk in keys:
        pks.setdefault(model, set()).add(pk)
    found = {}
    for model, keys in pks.items():
        for row in model.all_objects.select_for_update(of=('self',)).filter(pk__in=keys).order_by('pk'):
            found[(model, row.pk)] = row
    return found


# The fish, locked before any place (LOCK ORDER above): batches, then units.
FISH = ('farm.batch', 'farm.tank')


def lock_parents(*records, before=None):
    """The other side of a delete's locks (COR-5): locks what `records`, about to be saved live, point at, so that one
    being deleted at the same moment is waited for, and refuses a record under one deleted meanwhile, on its field. A
    department made in a site while the site was being deleted stayed live under it, where no page shows it.

    Only the links a delete follows (taken along, detached or refused: `_collect`): one it leaves alone (DO_NOTHING, a
    sample of a deleted unit) may point at a deleted record. `before`: the record as stored; of an edit only the links it
    changes are locked, as a delete locks the record itself. FOR NO KEY UPDATE: the delete's own lock and UPDATE wait, a
    row that only names the parent does not. The deepest first (LOCK ORDER above); inside the caller's transaction."""
    atomic.required('core.softdelete.lock_parents')
    own = {(type(record), record.pk) for record in records}
    links = [(record, link) for record in records for link in record._meta.concrete_fields
             if link.is_relation and issubclass(link.related_model, AuditedModel)
             and link.remote_field.on_delete is not models.DO_NOTHING
             and getattr(record, link.attname) is not None
             and (link.related_model, getattr(record, link.attname)) not in own
             and (before is None or getattr(before, link.attname) != getattr(record, link.attname))]
    pks = {}
    for record, link in links:
        pks.setdefault(link.related_model, set()).add(getattr(record, link.attname))
    found = {}
    for model in sorted(pks, key=_lock_rank):
        for row in model.all_objects.select_for_update(of=('self',), no_key=True).filter(pk__in=pks[model]).order_by('pk'):
            found[(model, row.pk)] = row
    for record, link in links:
        parent = found.get((link.related_model, getattr(record, link.attname)))
        if parent is not None and parent.is_deleted:
            raise ValidationError({link.name: ValidationError(
                _('%(field)s “%(record)s” is deleted.'),
                params={'field': capfirst(link.verbose_name), 'record': parent})})


def _lock_rank(model):
    """Where a model stands in the LOCK ORDER: the fish first, then the deepest first (a system before its department,
    a department before its site)."""
    label = model._meta.label_lower
    return FISH.index(label) if label in FISH else len(FISH), -_depth(model), label


@functools.cache
def _depth(model, below=frozenset()):
    """How many records stand above one of `model`, at most: 0 for a site, 1 for its department."""
    above = {link.related_model for link in model._meta.concrete_fields if link.is_relation
             and issubclass(link.related_model, AuditedModel)} - below - {model}
    return max((1 + _depth(parent, below | {model}) for parent in above), default=0)


def _still_under(row, link, parent, gone):
    """Whether `row`, as locked now, is live and still points through `link` at `parent`, a record the delete takes."""
    if row is None or row.is_deleted or parent not in gone:
        return False
    return getattr(row, row._meta.get_field(link).attname) == parent[1]


def taken_with(record):
    """`record`, deleted, and what its delete took along: the records pointing at it that were deleted in the same
    moment (execute), and theirs in turn; parents before their children, as read (restore locks them, the deepest
    first). A record deleted on its own before is not among them, nor what was only detached (`linked_again`)."""
    found, seen, above = [record], {(type(record), record.pk)}, [record]
    while above:
        kinds, below = {}, []
        for item in above:
            kinds.setdefault(type(item), []).append(item)
        for parent, items in kinds.items():             # a statement per link, not per record: a site goes with hundreds of units
            for relation in parent._meta.related_objects:
                model = relation.related_model
                if not relation.one_to_many or not issubclass(model, AuditedModel):
                    continue
                for child in (model.all_objects.order_by('pk')
                              .filter(**{f'{relation.field.name}__in': items}, is_deleted=True, deleted_at=record.deleted_at)):
                    if (model, child.pk) not in seen:
                        seen.add((model, child.pk))
                        below.append(child)
        found += below
        above = below
    return found


def missing_parents(records):
    """[(the link, the deleted record it points at)] of `records` (a delete's record and what it took along), for what does not
    come back with them: each has to be brought back first. Read as it is, seen or not: `may_see` says which to name."""
    coming = {(type(item), item.pk) for item in records}
    for item in records:
        for link in item._meta.concrete_fields:
            target = getattr(item, link.name) if link.is_relation else None
            if isinstance(target, AuditedModel) and target.is_deleted and (type(target), target.pk) not in coming:
                yield link, target


def may_see(record):
    """Whether the viewer of the moment may see `record`, one a link of another led to."""
    return not _any_hidden({(type(record), record.pk): record})


@dataclass(frozen=True)
class Taken:
    """A rule of what is unique that `record`, deleted, breaks if it comes back as it was: a live record has its value since."""
    record: models.Model
    field: models.Field         # the name, code or number a person can give a new value as they bring it back (`restore`), or None
    said: str                   # the rule's own words
    empty: bool = False         # whether it may come back with none (an organisation number; never a channel's name)


def taken(records):
    """[Taken] of `records` (comes_back), one per field, or per rule no field mends. Every record counts, seen or not, as it does
    for the rule in the database: a code a hidden unit took is taken, and that is all that is said of it (as when one is added)."""
    found = {}
    with sealing.system('the names and codes taken since'):
        for record in records:
            trial = _live(record)
            broken = [(_mended_by(constraint, record._meta) or (None,), str(constraint.get_violation_error_message()))
                      for constraint in _broken(trial) if isinstance(constraint, models.UniqueConstraint)]
            broken += [((record._meta.get_field(name),), str(said)) for name, said in trial.taken_values().items()]
            for fields, said in broken:
                for field in fields:
                    found.setdefault((type(record), record.pk, field.name if field else said),
                                     Taken(record, field, said, field is not None and _may_be_empty(record, field)))
    return list(found.values())


def _live(record, **values):
    """`record`, deleted, as it would stand live, with these values: a copy to ask the rules of."""
    trial = copy.copy(record)
    trial.is_deleted = False
    for name, value in values.items():
        setattr(trial, name, value)
    return trial


def _broken(trial):
    """The constraints of its table `trial` breaks."""
    broken = []
    for constraint in trial._meta.constraints:
        try:
            constraint.validate(type(trial), trial)
        except ValidationError:
            broken.append(constraint)
    return broken


def _empty(field):
    return None if field.null else ''


def _may_be_empty(record, field):
    """Whether `record` may come back without `field`: the field allows none, and so does every rule of its table (a channel has
    a name, a direct conversation none: the same column)."""
    if not field.blank:
        return False
    standing = {constraint.name for constraint in _broken(_live(record)) if field not in _mended_by(constraint, record._meta)}
    return {constraint.name for constraint in _broken(_live(record, **{field.name: _empty(field)}))} <= standing


def _mended_by(constraint, meta):
    """The fields of a broken rule a person can give another value: a text (a name, a code), and a number the rule is about
    alone (a site's lokalitetsnummer). Not a link, a choice, or a figure beside them: the record would be another one. None of a
    rule that is not about what is unique."""
    if not isinstance(constraint, models.UniqueConstraint):
        return []
    names = dict.fromkeys([*constraint.fields, *(part.name for expression in constraint.expressions
                                                 for part in (expression.flatten() if hasattr(expression, 'flatten') else [expression])
                                                 if isinstance(part, models.F))])
    fields = [meta.get_field(name) for name in names]
    return [field for field in fields if field.editable and not field.choices
            and (isinstance(field, models.CharField) or len(fields) == 1 and isinstance(field, models.IntegerField))]


def comes_back(record):
    """(what comes back with the deleted `record` (`taken_with`), whether some of it is hidden from the viewer: then it is not
    theirs to bring back, as a delete that reaches it is not theirs)."""
    with sealing.system('what a delete took along'):
        found = taken_with(record)
    return found, _any_hidden({(type(item), item.pk): item for item in found})


def linked_again(records):
    """(the records that stayed and get their link to one of `records` back with them, [(record, link)]; whether one is hidden from
    the viewer: the restore is refused to them then, `restore`). `records`: a delete's record and what it took along
    (`comes_back`). One that is deleted or linked elsewhere by now is not among them; the restore says it."""
    kept = _detached_from(records, records[0].deleted_at)
    with sealing.system('the links a delete kept'):
        pks = {}
        for model, pk in _keys_of(kept):
            pks.setdefault(model, set()).add(pk)
        rows = {(model, row.pk): row for model, its in pks.items() for row in _named(model.all_objects.filter(pk__in=its))}
    found = [(rows.get(_key_of(each)), each.link) for each in kept]
    return ([(row, row._meta.get_field(link)) for row, link in found
             if row is not None and not row.is_deleted and getattr(row, row._meta.get_field(link).attname) is None],
            _any_hidden(rows))


def restore(record, user, renamed=None):
    """Brings a deleted record back with what its delete took along (taken_with), each checked like a new one:
    refused when a record one of them points at is deleted and does not come back with them (bring that back first),
    when a code was taken meanwhile, or when another restore was first. They are locked the deepest first and the
    record last (LOCK ORDER above), so two restores take turns; it all comes back or nothing does. Each change is
    logged. A link the delete cleared (SET_NULL: a unit's system, a system's department, a piece of equipment's supplier) the
    delete kept (DetachedLink), and the restore puts it back (`_relink`), logged, but one changed since, which stays as
    it is; one of a record the person may not see is refused to them, unnamed (`reaches_hidden`), and kept. A link the
    person may not give does not come back by them (AuditedModel.withheld_on_restore: a department's manager). Returns
    what was not put back, and why, in the reader's language (the page Deleted records and the admin's action show it).

    `renamed`: {(model, key, field's name): the value to come back with}, for a name, a code or a number that a live record has
    taken meanwhile (`taken`), of the record or of what went along; any other field is not the restore's to change. What went
    along and is hidden from the person is not left behind unsaid: the restore is refused to them, as the delete would be."""
    model = type(record)
    with transaction.atomic():
        read = model.all_objects.filter(pk=record.pk).first() or record
        collected, unseen = comes_back(read) if read.is_deleted else ([read], False)
        if unseen:
            raise ValidationError(reaches_hidden())
        kept = _detached_from(collected, read.deleted_at) if read.is_deleted else []
        # The records whose link the delete cleared hang below what it deleted: locked first (LOCK ORDER above), and
        # read as the system, the restore's own bookkeeping, so that one hidden from the person is found, never lost
        # unseen (review 1 of core-fixes-1, M1). Such a link is not put back by them, nor dropped: the restore is
        # refused, as a delete that reaches a record they may not see is (`_hide`), and someone who sees it restores.
        with sealing.system('the restore’s kept links'):
            held = _locked_keys(_keys_of(kept))
        if _any_hidden(held):
            raise ValidationError(reaches_hidden())
        rows = _locked(list(reversed(collected)))
        record = rows.get((model, record.pk), record)
        if not record.is_deleted or record.deleted_at != read.deleted_at:
            raise ValidationError(_('“%(record)s” is not deleted.'), params={'record': record})
        # As locked, parents before their children: what is still deleted at the moment of this record's delete (a
        # restore meanwhile took it back).
        records = [row for row in (rows.get((type(item), item.pk)) for item in collected)
                   if row is not None and row.is_deleted and row.deleted_at == read.deleted_at]
        for item in records:
            if item.service_written:
                # Its service is its one writer (AuditedModel.service_written): brought back here it would skip the
                # service's rules (who may, the person's employment, the plan's rules).
                raise ValidationError(_('%(kind)s “%(record)s” is written on its own page only, by the rules of that '
                                        'page: it is not restored here; enter it again there.'),
                                      params={'kind': capfirst(item._meta.verbose_name), 'record': item})
        lock_parents(*records)
        # One object for each, whoever points at it: a unit asked of its department as read before (deleted still) was refused
        # ("This production department is not on any site"), and no department with a unit in it ever came back.
        standing = {(type(item), item.pk): item for item in records}
        for item in records:
            for link in item._meta.concrete_fields:
                above = standing.get((link.related_model, getattr(item, link.attname))) if link.is_relation else None
                if above is not None:
                    setattr(item, link.name, above)
        for link, target in missing_parents(records):
            if not may_see(target):
                raise ValidationError(reaches_hidden())
            raise ValidationError(_('%(field)s “%(record)s” is deleted.'),
                                  params={'field': capfirst(link.verbose_name), 'record': target})
        before = _rename(records, renamed or {})
        withheld = []
        for item in records:
            for name, why in item.withheld_on_restore(user).items():
                withheld.append((item, item._meta.get_field(name), getattr(item, name), why))
                setattr(item, name, None)
            item.is_deleted, item.deleted_at, item.deleted_by = False, None, None
            item.updated_by = user
            item.version += 1
            # Re-checks the constraints among live records, e.g. a code taken meanwhile; the records coming back
            # together cannot clash with one another, they were live together.
            with _naming(item, record):
                item.validate_unique()
                item.validate_constraints()
                reasons = item.restore_refusals()
                if reasons:
                    raise ValidationError(reasons)
        for item in records:
            with _naming(item, record):
                try:
                    with transaction.atomic():
                        item.save()
                except IntegrityError as error:    # taken by a record committed after the check
                    constraint = violated_constraint(type(item), error)
                    said = trigger_said(error) if constraint is None else str(constraint.get_violation_error_message())
                    if not said:
                        raise
                    raise ValidationError(said) from None
                except ValidationError as error:   # a guard's (farm.withdrawal_gate): in its words for a reader, where it has them
                    raise ValidationError(getattr(error, 'said', '') or error.messages) from None
        for item in records:
            with _naming(item, record):
                item.clean_fields()
                item.clean()       # the model's own rules, with everything that comes back live again
            with audit.source_language():       # as stored: a code is kept in capitals, however it was typed
                given = {str(capfirst(item._meta.get_field(name).verbose_name)): [was, getattr(item, name)]
                         for name, was in before.get((type(item), item.pk), {}).items()}
            audit.record(user, AuditLog.Action.RESTORE, item, given or None)
        notes, used = [], []
        for item, link, was, why in withheld:
            with audit.source_language():
                audit.record(user, AuditLog.Action.UPDATE, item, {str(capfirst(link.verbose_name)): [str(was), None]})
            notes.append(_('%(kind)s “%(record)s” came back without its %(field)s “%(was)s”. %(why)s') % {
                'kind': capfirst(item._meta.verbose_name), 'record': item, 'field': lower(link.verbose_name),
                'was': was, 'why': why})
        coming_back = {(item._meta.label_lower, str(item.pk)): item for item in records}
        for each in kept:
            target = coming_back.get((each.target_type, each.target_id))
            if target is None:          # what it pointed at was brought back before, on its own
                continue
            used.append(each.pk)
            row = held.get(_key_of(each))
            if row is not None:
                notes.extend(_relink(row, each.link, target, user))
        DetachedLink.objects.filter(pk__in=used).delete()
        return notes


@contextmanager
def _naming(item, record):
    """A refusal of something that went along with `record` says which it is: "Another unit already uses this code" alone sends
    the person looking."""
    try:
        yield
    except ValidationError as error:
        if item is record:
            raise
        raise ValidationError(_('%(kind)s “%(record)s”: %(reasons)s') % {
            'kind': capfirst(item._meta.verbose_name), 'record': item, 'reasons': ' '.join(error.messages)}) from None


def _rename(records, renamed):
    """Gives `records` the values they come back with (`restore`), only for what a live record has taken; {(model, key): {field's
    name: what it was}}. An optional one (an organisation number) may come back empty."""
    before = {}
    for each in taken(records) if renamed else ():
        item, field = each.record, each.field
        key = (type(item), item.pk)
        if field is None or (*key, field.name) not in renamed:
            continue
        text = ' '.join(str(renamed[(*key, field.name)]).split())
        with _naming(item, records[0]):
            try:
                if not text and not each.empty:
                    raise ValidationError(field.error_messages['blank'])
                value = field.clean(item.as_entered(field.name, text), item) if text else _empty(field)
            except ValidationError as error:
                raise ValidationError(f'{capfirst(field.verbose_name)}: {" ".join(error.messages)}') from None
        before.setdefault(key, {})[field.name] = getattr(item, field.name)
        setattr(item, field.name, value)
    return before


def _any_hidden(rows):
    """Whether one of `rows` ({(model, pk): row}, read as the system) is hidden from the viewer of the moment."""
    by_model = {}
    for model, pk in rows:
        by_model.setdefault(model, set()).add(pk)
    return any(sealing.seal_of(model) is not None and model.all_objects.filter(pk__in=pks).count() != len(pks)
               for model, pks in by_model.items())


def _detached_from(records, moment):
    """The links the delete of `moment` cleared that pointed at `records` (DetachedLink), oldest first."""
    targets = {}
    for record in records:
        targets.setdefault(record._meta.label_lower, []).append(str(record.pk))
    if not targets:
        return []
    pointing = models.Q()
    for label, pks in targets.items():
        pointing |= models.Q(target_type=label, target_id__in=pks)
    return list(DetachedLink.objects.filter(pointing, deleted_at=moment).order_by('pk'))


def _key_of(kept):
    """(model, pk) of the record whose link a DetachedLink kept."""
    from django.apps import apps
    model = apps.get_model(kept.entity_type)
    return model, model._meta.pk.to_python(kept.entity_id)


def _keys_of(kept):
    return [_key_of(each) for each in kept]


def _relink(row, link, target, user):
    """Points `link` of `row` (as locked now), which the delete cleared, at `target` again, which the restore brings
    back, logged as the clearing was: [] when put back, else [why not]. What happened to the record since the delete is
    kept, never undone (a later change wins): deleted since, or given another value since, it stays so; one its model's
    rules refuse now (clean, relink_refusals: a unit moved to another site, a withdrawal the loop would change) is left
    out of it. Each is said."""
    field = row._meta.get_field(link)
    words = {'kind': capfirst(row._meta.verbose_name), 'record': row, 'field': lower(field.verbose_name),
             'target': target}
    if row.is_deleted:
        return [_('%(kind)s “%(record)s” is deleted: its %(field)s is not put back.') % words]
    now = getattr(row, field.attname)
    if now is not None:
        if now == target.pk:
            return []
        return [_('%(kind)s “%(record)s” keeps its %(field)s “%(now)s”, set after the delete.')
                % {**words, 'now': getattr(row, link)}]
    setattr(row, link, target)
    try:
        row.clean()
        row.validate_constraints()
        reasons = row.relink_refusals(link, target)
    except ValidationError as error:
        reasons = error.messages
    if reasons:
        setattr(row, link, None)
        return [_('%(kind)s “%(record)s” is not put back in “%(target)s”: %(reasons)s')
                % {**words, 'reasons': ' '.join(str(reason) for reason in reasons)}]
    row.relink(link, target, user)
    with audit.source_language():
        audit.record(user, AuditLog.Action.UPDATE, row, {str(capfirst(field.verbose_name)): [None, str(target)]})
    return []
