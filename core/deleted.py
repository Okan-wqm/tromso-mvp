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
from django.db.models import Value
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


def moments(models, where, named=None):
    """The moments (deleted_at) at which a record of `models` was deleted, the newest first: a queryset, one statement."""
    each = [_of(model, where, named).order_by().values_list('deleted_at', flat=True).distinct() for model in models]
    return each[0].union(*each[1:]).order_by('-deleted_at')


def deletions(at, models):
    """[Deletion] of the moments `at`, newest first: the records that were deleted themselves, each with how many went along.
    `models`: only the deletions whose own record is of one of them."""
    everything = kinds()
    each = [_of(model, {'deleted_at__in': at}).order_by().annotate(of_kind=Value(model._meta.label)).values_list('of_kind', flat=True)
            .distinct() for model in everything]
    held = set(each[0].union(*each[1:])) if at else set()
    rows = {(model, record.pk): record for model in everything if model._meta.label in held
            for record in _of(model, {'deleted_at__in': at}).select_related('deleted_by')}
    roots = {}
    for key in rows:
        roots.setdefault(_root(key, rows), []).append(key)
    roots = {key: under for key, under in roots.items() if key[0] in models}
    names = _names([rows[key] for key in roots])
    found = [Deletion(rows[key], names[key], along=len(under) - 1, reason=getattr(rows[key], 'void_reason', '') or '')
             for key, under in roots.items()]
    return sorted(found, key=lambda each: (each.record.deleted_at, str(each.record.pk)), reverse=True)


def _names(records):
    """{(model, pk): the name of the deleted record} as the activity log says it of its delete (what the search looks in), in the
    reader's language; its own where no entry names it."""
    named = {(name, str(record.pk)): (type(record), record.pk) for record in records for name in audit.entity_types(type(record))}
    said = {named[entry.entity_type, entry.entity_id]: entry.shown_label for entry in AuditLog.objects.filter(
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
    models = [model for model in chosen if asked['kind'] in ('', model._meta.db_table)
              and asked['back'] in ('', BACK if restorable(model) else AGAIN)]
    where = {}
    people = get_user_model().objects.filter(pk__in=_people(every)).order_by('username')
    person, _offered = query.named(asked['user'], people, get_user_model().objects)
    if person is not None:
        where['deleted_by'] = person
    else:
        asked['user'] = ''
    for name, end in (('from', False), ('to', True)):
        day = dates.read_day(asked[name])
        if day is None:
            asked[name] = ''
        else:
            where['deleted_at__lte' if end else 'deleted_at__gte'] = dates.edge(day, end)
    page = query.paged(moments(models, where, _named(asked['q']) if asked['q'] else None) if models else [], PAGE_SIZE,
                       request.GET.get('page'))
    rows = deletions(list(page.object_list), models)
    sealing.note_reads([row.record.pk for row in rows], 'core:deleted')
    kept = {key: value for key, value in asked.items() if value}
    return render_page(request, 'core/deleted.html', {
        'title': _('Deleted records'), 'eyebrow': _('Administration'), 'rows': rows, 'page': page, 'asked': asked,
        'kept': urlencode(kept), 'filtered': bool(kept), 'people': people,
        'areas': [(area.key, area.label) for area in held.values() if any(model in area.models for model in every)],
        'kinds': sorted(((model._meta.db_table, capfirst(model._meta.verbose_name_plural)) for model in chosen),
                        key=lambda each: alphabetical(each[1])),
        'ways': ((BACK, _('Can be brought back')), (AGAIN, _('Entered again on its page')))})


def _people(models):
    each = [_of(model, {'deleted_by__isnull': False}).order_by().values_list('deleted_by', flat=True).distinct()
            for model in models]
    return list(each[0].union(*each[1:]))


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
    given = {}
    if request.method == 'POST':
        if not (back and may):
            raise PermissionDenied
        given = {name.removeprefix('new-'): value for name, value in request.POST.items() if name.startswith('new-')}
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
    return render_page(request, 'core/deleted_record.html', _said(request, record, back, may, kept, given))


def _name(record):
    return _names([record])[type(record), record.pk]


def _said(request, record, back, may, kept, given):
    from .control import page_of
    along = softdelete.taken_with(record)
    sealing.note_reads([each.pk for each in along], 'core:deleted_record')
    groups = {}
    for each in along[1:]:
        groups.setdefault(type(each), []).append(each)
    entries = audit.readable(request.user, AuditLog.objects.filter(
        entity_type__in=audit.entity_types(type(record)), entity_id=str(record.pk)).order_by('-created_at', '-pk'))
    meta = record._meta
    parents = {(type(target), target.pk): target for _link, target in softdelete.missing_parents(along)}.values() if back else ()
    return {
        'title': _name(record), 'eyebrow': capfirst(meta.verbose_name), 'record': record, 'back': back, 'may': may, 'kept': kept,
        'reason': getattr(record, 'void_reason', ''),
        'along': [(capfirst(model._meta.verbose_name_plural), len(rows), rows[:SHOWN_ALONG], max(len(rows) - SHOWN_ALONG, 0))
                  for model, rows in groups.items()],
        'missing': [{'kind': capfirst(target._meta.verbose_name), 'name': str(target),
                     'url': reverse('core:deleted_record', args=[target._meta.db_table, target.pk])}
                    for target in parents if softdelete.may_see(target)],
        'unseen': [softdelete.reaches_hidden()] if any(not softdelete.may_see(target) for target in parents) else [],
        'taken': [{'name': field.name, 'label': capfirst(field.verbose_name), 'value': given.get(field.name, getattr(record, field.name)),
                   'most': field.max_length} for field in softdelete.taken_names(record)] if back else [],
        'page_of': page_of(type(record), request.user), 'entries': list(entries[:ENTRIES])}
