"""Company › Administration › Deleted records: every record that was deleted or voided, newest first, with who did it, when and
why, and the way back of each. A deleted record comes back with one press, by the one restore there is
(core.softdelete.restore: what its delete took along comes with it, each checked like a new one). A voided record, and one
its service alone writes, does not come back: it is entered again on its page, where the checks run.

One line is one deletion: a site's delete stamps its tanks with the same moment (softdelete.execute), so they stand with
the site, not as lines of their own. The pages are open to whoever may browse the database, where every deleted row has always
been readable; bringing a record back asks the right to change its kind besides, as the admin's Restore does."""
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cache
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Value
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_safe

from . import audit, dates, database, query, sealing, softdelete
from .crud import render_page
from .datamap import project_models, restorable
from .models import AuditedModel, AuditLog
from .text import alphabetical, capfirst

PAGE_SIZE = 50
SHOWN_ALONG = 20            # the records that went along named on a record's page; the rest are counted
ENTRIES = 10                # the last changes shown there
ASKED_FOR = 3               # of the kind or the name asked for that went with another, named on its line
BACK, AGAIN = 'back', 'again'
FILTERS = ('q', 'area', 'kind', 'user', 'back', 'from', 'to')


@cache
def kinds():
    """Every kind of record that is only marked as deleted, but those whose deleted rows are no one's mistake to look up
    (config.control.NOT_LISTED)."""
    from config.control import NOT_LISTED
    return tuple(model for model in project_models() if issubclass(model, AuditedModel) and model._meta.label not in NOT_LISTED)


@dataclass
class Deletion:
    """One line: the record, its kind, and what went with it."""
    record: AuditedModel
    name: str
    along: int = 0
    asked: list = field(default_factory=list)   # the names of those that went along which the filters asked for, when it is not the record
    more: int = 0                               # and how many more of them there are
    reason: str = ''
    kind: str = field(init=False)
    table: str = field(init=False)
    back: bool = field(init=False)

    def __post_init__(self):
        meta = self.record._meta
        self.kind, self.table, self.back = capfirst(meta.verbose_name), meta.db_table, restorable(type(self.record))


def _of(model, where, named=None):
    rows = model.all_objects.filter(is_deleted=True, **where)
    return rows if named is None else rows.filter(pk__in=named.get(model, ()))


def _named(text):
    """{model: [the keys of its records]} whose name held `text` when they were deleted, as the activity log kept it."""
    from . import logsaid
    from .find import matching
    of_type, found = defaultdict(list), defaultdict(list)           # two kinds may share a name ("channel": a sensor's, a group's)
    for model in kinds():
        for name in audit.entity_types(model):
            of_type[name].append(model)
    entries = AuditLog.objects.filter(matching(text, 'entity_label') | logsaid.finding(text),
                                      action__in=(AuditLog.Action.DELETE, AuditLog.Action.VOID))
    for kind, pk in entries.order_by().values_list('entity_type', 'entity_id').distinct():
        for model in of_type.get(kind, ()):
            with suppress(ValidationError):                         # another kind's key
                found[model].append(model._meta.pk.to_python(pk))
    return found


def _itself(model, where):
    """Those of `_of` that were deleted themselves: nothing they point at went in the same moment (`_root`, in SQL)."""
    rows = _of(model, where)
    for link in model._meta.concrete_fields:
        if link.is_relation and link.related_model in kinds():
            rows = rows.exclude(Exists(link.related_model.all_objects.filter(
                pk=OuterRef(link.attname), is_deleted=True, deleted_at=OuterRef('deleted_at'))))
    return rows


def _united(each, column):
    """The values of a column told apart over several kinds of record, in one statement and in no order: Django gives a union its
    first model's own, whose column is not among the values."""
    first, *others = [rows.order_by().values_list(column, flat=True).distinct() for rows in each]
    return first.union(*others).order_by()


def _moments(each):
    return _united(each, 'deleted_at')


def moments(models, where, named=None, back=''):
    """The moments (deleted_at) at which a record of `models` was deleted, itself or with another, the newest first: a queryset,
    one statement. `back`: only those of a record that was deleted itself and has that way back."""
    found = _moments(_of(model, where, named) for model in models)
    if back:
        found = found.intersection(_moments(_itself(model, where) for model in kinds() if _way(model) == back))
    return found.order_by('-deleted_at')


def _way(model):
    return BACK if restorable(model) else AGAIN


def deletions(at, models, named=None, back=''):
    """[Deletion] of the moments `at`, newest first: the records that were deleted themselves, each with how many went along.
    Asked for a kind or a name (`models`, `named`: `moments`), one that went with another is found on the other's line, by its
    name there: a tank that went with its site is looked for among the tanks. `back`: only those with that way back."""
    everything = kinds()
    held = set(_united((_of(model, {'deleted_at__in': at}).annotate(of_kind=Value(model._meta.label)) for model in everything),
                       'of_kind')) if at else set()
    rows = {(model, record.pk): record for model in everything if model._meta.label in held
            for record in _of(model, {'deleted_at__in': at}).select_related('deleted_by')}
    roots = {}
    for key in rows:
        roots.setdefault(_root(key, rows), []).append(key)
    asked = {key: [each for each in under if each[0] in models and (named is None or each[1] in named.get(each[0], ()))]
             for key, under in roots.items() if back in ('', _way(key[0]))}
    asked = {key: [] if key in found else found for key, found in asked.items() if found}
    names = _names([rows[key] for key in {*asked, *(each for found in asked.values() for each in found[:ASKED_FOR])}])
    found = [Deletion(rows[key], names[key], along=len(roots[key]) - 1, reason=_why(rows[key]),
                      asked=[names[each] for each in went[:ASKED_FOR]], more=max(len(went) - ASKED_FOR, 0))
             for key, went in asked.items()]
    return sorted(found, key=lambda each: (each.record.deleted_at, str(each.record.pk)), reverse=True)


def _why(record):
    """Why it was deleted, as its kind keeps it: a voided one's reason, and a replicate's reason for leaving its trial."""
    return getattr(record, 'void_reason', '') or getattr(record, 'left_reason', '') or ''


def _names(records):
    """{(model, pk): the name of the deleted record} as the activity log says it of its delete (what the search looks in), in the
    reader's language; its own where no entry names it."""
    named = {(name, str(record.pk)): (type(record), record.pk) for record in records for name in audit.entity_types(type(record))}
    said = {named[entry.entity_type, entry.entity_id]: entry.shown_label() for entry in AuditLog.objects.filter(
        entity_type__in={name for name, _pk in named}, entity_id__in={pk for _name, pk in named},
        action__in=(AuditLog.Action.DELETE, AuditLog.Action.VOID)).order_by('created_at', 'pk')
        if (entry.entity_type, entry.entity_id) in named}
    return {(type(record), record.pk): said.get((type(record), record.pk)) or str(record) for record in records}


def _root(key, rows):
    """What was deleted itself when the record `key` went: up the links to records deleted in the same moment."""
    passed = set()
    while key not in passed:
        passed.add(key)
        record = rows[key]
        for link in record._meta.concrete_fields:
            above = (link.related_model, getattr(record, link.attname)) if link.is_relation else None
            if above in rows and rows[above].deleted_at == record.deleted_at and above not in passed:
                key = above
                break
    return key


def _allowed(view):
    return permission_required(database.PERMISSION, raise_exception=True)(view)


@_allowed
@require_safe
def deleted(request):
    from .control import areas
    asked = {key: request.GET.get(key, '').strip() for key in FILTERS}
    every = kinds()
    held = {area.key: area for area in areas()}
    asked['area'] = asked['area'] if asked['area'] in held else ''
    chosen = [model for model in every if not asked['area'] or model in held[asked['area']].models]
    asked['kind'] = asked['kind'] if asked['kind'] in {model._meta.db_table for model in chosen} else ''
    asked['back'] = asked['back'] if asked['back'] in (BACK, AGAIN) else ''
    models = [model for model in chosen if asked['kind'] in ('', model._meta.db_table)]
    where = {}
    people = get_user_model().objects.filter(pk__in=_people(every)).order_by('username')
    person, people = query.named(asked['user'], people, get_user_model().objects)
    if person is not None:
        where['deleted_by'] = person
    else:
        asked['user'] = ''
    for name, end in (('from', False), ('to', True)):
        day = dates.read_day(asked[name], request)
        if day is None:
            asked[name] = ''
        else:
            where['deleted_at__lte' if end else 'deleted_at__gte'] = dates.edge(day, end)
    named = _named(asked['q']) if asked['q'] else None
    page = query.paged(moments(models, where, named, asked['back']), PAGE_SIZE, request.GET.get('page'))
    rows = deletions(list(page.object_list), models, named, asked['back'])
    sealing.note_reads([row.record.pk for row in rows], 'core:deleted')
    kept = {key: value for key, value in asked.items() if value}
    return render_page(request, 'core/deleted.html', {
        'title': _('Deleted records'), 'eyebrow': _('Administration'), 'rows': rows, 'page': page, 'asked': asked,
        'kept': urlencode(kept), 'filtered': bool(kept), 'people': people,
        'here': urlencode({**kept, **({'page': page.number} if page.number > 1 else {})}),     # a record leads back to this page
        'areas': [(area.key, area.label) for area in held.values() if any(model in area.models for model in every)],
        'kinds': sorted(((model._meta.db_table, capfirst(model._meta.verbose_name_plural)) for model in chosen),
                        key=lambda each: alphabetical(each[1])),
        'ways': ((BACK, _('Can be brought back')), (AGAIN, _('Entered again on its page')))})


def _people(models):
    return list(_united((_of(model, {'deleted_by__isnull': False}) for model in models), 'deleted_by'))


def _found(table, pk):
    shown = database.find(table)
    if shown is None or shown.model not in kinds():
        raise Http404
    try:
        found = shown.model.all_objects.filter(is_deleted=True).select_related('deleted_by').filter(pk=pk).first()
    except (ValidationError, ValueError):
        found = None
    if found is None:
        raise Http404
    return found


@_allowed
@require_http_methods(['GET', 'HEAD', 'POST'])
def deleted_record(request, table, pk):
    """One deleted record: what was deleted, what went along, its last changes, and its way back."""
    record = _found(table, pk)
    back = restorable(type(record))
    may = request.user.has_perm(f'{record._meta.app_label}.change_{record._meta.model_name}')
    kept = urlencode([(key, value) for key, value in request.GET.items() if key in (*FILTERS, 'page')])
    if request.method == 'POST':
        if not (back and may):
            raise PermissionDenied
        given = {(type(each.record), each.record.pk, each.field.name): request.POST[_box(each)]
                 for each in softdelete.taken(softdelete.comes_back(record)[0]) if each.field and _box(each) in request.POST}
        try:
            with transaction.atomic():
                notes = softdelete.restore(record, request.user, given)
        except ValidationError as error:
            messages.error(request, _('%(record)s was not brought back: %(reasons)s') % {
                'record': _name(record), 'reasons': ' '.join(error.messages)})
            record = _found(table, pk)
        else:
            messages.success(request, _('%(kind)s “%(record)s” is back.') % {
                'kind': capfirst(record._meta.verbose_name), 'record': type(record).all_objects.get(pk=record.pk)})
            for note in notes:
                messages.warning(request, note)
            return redirect(f"{reverse('core:deleted')}{'?' if kept else ''}{kept}")
    return render_page(request, 'core/deleted_record.html', _said(request, record, back, may, kept))


def _box(taken):
    """The name of the box a new value of `taken` (softdelete.Taken) is typed in."""
    return f'new-{taken.record._meta.db_table}-{taken.record.pk}-{taken.field.name}'


def _name(record):
    return _names([record])[type(record), record.pk]


def _said(request, record, back, may, kept):
    from .control import page_of
    along = softdelete.taken_with(record)
    sealing.note_reads([each.pk for each in along], 'core:deleted_record')
    groups = {}
    for each in along[1:]:
        groups.setdefault(type(each), []).append(each)
    entries = audit.readable(request.user, AuditLog.objects.filter(
        entity_type__in=audit.entity_types(type(record)), entity_id=str(record.pk)).order_by('-created_at', '-pk'))
    meta = record._meta
    return {
        'title': _name(record), 'eyebrow': capfirst(meta.verbose_name), 'record': record, 'back': back, 'may': may, 'kept': kept,
        'reason': _why(record),
        # of a kind the list leaves out (config.control.NOT_LISTED: a channel's participants), how many
        'along': [(capfirst(model._meta.verbose_name_plural), len(rows), *((rows[:SHOWN_ALONG], max(len(rows) - SHOWN_ALONG, 0))
                                                                          if model in kinds() else ((), 0)))
                  for model, rows in groups.items()],
        **(_in_the_way(request, record) if back else {}),
        'page_of': page_of(type(record), request.user), 'entries': list(entries[:ENTRIES])}


def _in_the_way(request, record):
    """What stands between a deleted record and its way back, told before it is pressed: what has to come back first, what the
    person may not see, a value another record has since that has to change, and what no new value mends."""
    coming, hidden = softdelete.comes_back(record)
    parents = {(type(target), target.pk): target for _link, target in softdelete.missing_parents(coming)}.values()
    linked, unseen = softdelete.linked_again(coming)
    if hidden or unseen or not all(softdelete.may_see(target) for target in parents):
        return {'stopped': [softdelete.reaches_hidden()]}
    taken = softdelete.taken(coming)
    return {
        'linked': [_whose(row) for row, _link in linked],
        'missing': [{'kind': capfirst(target._meta.verbose_name), 'name': str(target),
                     'url': reverse('core:deleted_record', args=[target._meta.db_table, target.pk])} for target in parents],
        'stopped': [each.said if each.record is record else f'{_whose(each.record)}: {each.said}' for each in taken if not each.field],
        'taken': [{'name': _box(each), 'label': capfirst(each.field.verbose_name), 'of': '' if each.record is record else
                   _whose(each.record), 'said': each.said, 'value': request.POST.get(_box(each), getattr(each.record, each.field.name)),
                   'most': each.field.max_length, 'optional': each.empty} for each in taken if each.field]}


def _whose(record):
    return f'{capfirst(record._meta.verbose_name)} {record}'
