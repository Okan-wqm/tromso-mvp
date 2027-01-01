"""Which records changed after a report was filed, and so why it no longer matches them: each record the report read that
was made, corrected or voided since, when and by whom, for the report's page. Nothing of it is kept: the records are those
the report's fingerprint is taken over (compute.scope), their own times say that they changed, and the activity log says
what was done, by whom, under the name the log gives them; an entry in place of a voided one (`replaces`) is one line.

A record the person may not read (a confidential experiment's, or of a tab they do not have) is counted and nothing else is
said of it: no kind, unit, day or person. The count is no secret of the reader's: the report's own figures, which they read
whole (compute.compute), moved with it."""
import uuid
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode

from django.db.models import F, Q
from django.urls import reverse
from django.utils.translation import gettext as _

from core import audit, sealing
from core.models import AuditLog
from farm.models import HandlingPlanItem, Tank

from . import compute

MOST = 25           # lines on the page, the newest first; the rest are counted


@dataclass(frozen=True)
class Line:
    how: str
    what: str
    when: datetime
    who: str
    url: str = ''             # its entries in the activity log, for who may open it
    in_place_of: str = ''     # the voided record it was entered in place of


@dataclass(frozen=True)
class Changes:
    lines: tuple
    more: int                 # lines beyond the newest MOST
    unseen: int               # changed records the person may not read

    def __bool__(self):
        return bool(self.lines or self.unseen)


def _ids(keys):
    found = set()
    for key in keys:
        try:
            found.add(uuid.UUID(str(key).partition('/')[0]))
        except ValueError:
            continue
    return found


def _read(report):
    """{model: the condition of the rows a report read}: those of its scope, and the units and the harvest plans it was
    filed with that have left it since (a unit moved to another site, a plan to another week)."""
    content, models = report.snapshot.content, {}
    for _label, rows in compute.scope(report, version=report.snapshot.scope_version):
        if any(field.name == 'updated_at' for field in rows.model._meta.concrete_fields):
            models[rows.model] = models.get(rows.model, Q()) | Q(pk__in=rows.order_by().values('pk'))
    units = content.get('units')
    for model, filed in ((Tank, units if isinstance(units, dict) else ()), (HandlingPlanItem, content.get('items') or ())):
        if ids := _ids(filed):
            models[model] = models.get(model, Q()) | Q(pk__in=ids)
    return models


def since_filed(report, user):
    """The Changes of the records the filed `report` read, since its content was frozen, as `user` may read them. A record both
    made and voided since is in neither the filed figures nor today's, and is left out."""
    taken = report.snapshot.created_at
    rows = {}                                           # model -> {id: the row's own account of its last change}
    with sealing.system('the regulatory report'):      # every record, as the report read them; said below as the person's
        for model, read in _read(report).items():
            # (a water sample's is a plain id, as no foreign key points at a hypertable: its column is named as the field)
            replaces = [F(field.attname) for field in model._meta.concrete_fields if field.name == 'replaces']
            found = model.all_objects.filter(read).filter(
                Q(created_at__gt=taken) | Q(updated_at__gt=taken) | Q(deleted_at__gt=taken)
            ).exclude(created_at__gt=taken, is_deleted=True).values(
                'pk', 'created_at', 'updated_at', 'deleted_at', 'is_deleted', 'created_by__username',
                'updated_by__username', 'deleted_by__username', **({'in_place_of': replaces[0]} if replaces else {}))
            if records := {row['pk']: row for row in found}:
                rows[model] = records
    found, unseen = [], 0                               # (model, the entry, that of the record it is in place of)
    for model, records in rows.items():
        shown = {}
        if user.has_perm(f'{model._meta.app_label}.view_{model._meta.model_name}'):
            hidden = sealing.hidden_among(model, records)
            shown = {pk: row for pk, row in records.items() if pk not in hidden}
        said = _said(model, shown, taken)
        unseen += len(records) - len(said)
        replaced = {row.get('in_place_of') for pk, row in shown.items() if pk in said} & said.keys()
        found += [(model, entry, said.get(shown[pk].get('in_place_of'))) for pk, entry in said.items() if pk not in replaced]
    found.sort(key=lambda change: change[1].created_at, reverse=True)
    newest = found[:MOST]
    _name(newest)
    return Changes(tuple(_line(user, entry, before) for _model, entry, before in newest), len(found) - len(newest), unseen)


def _line(user, entry, before):
    kind = str(entry.shown_type())                                      # as every page of the log names a record
    return Line(_('Corrected') if before else entry.get_action_display(),
                f'{kind[:1].upper()}{kind[1:]} · {entry.shown_label()}', entry.created_at, entry.user_name,
                _log_url(user, entry), before.shown_label() if before else '')


def _said(model, rows, taken):
    """{id: the newest entry of the activity log since `taken`} of the rows (`since_filed`); a change the log has no entry of
    is said by the record itself, in an entry without its name (`_name`). One the log keeps from the person is left out."""
    if not rows:
        return {}
    ids = {str(pk): pk for pk in rows}
    kinds = audit.entity_types(model)
    entries = {ids[entry.entity_id]: entry for entry in audit.about(kinds).filter(
        entity_id__in=ids, created_at__gt=taken).order_by('entity_id', '-created_at').distinct('entity_id')}
    silent = {str(pk): pk for pk in rows.keys() - entries.keys()}
    if silent:
        with sealing.system('the regulatory report'):
            kept = set(audit.about(kinds).filter(entity_id__in=silent, created_at__gt=taken)
                       .values_list('entity_id', flat=True))
        for entity_id, pk in silent.items():
            if entity_id in kept:
                continue
            row = rows[pk]
            action, how = ((AuditLog.Action.VOID, 'deleted') if row['is_deleted'] else
                           (AuditLog.Action.CREATE, 'created') if row['created_at'] > taken else
                           (AuditLog.Action.UPDATE, 'updated'))
            entries[pk] = AuditLog(action=action, entity_type=audit.entity_type_of(model), entity_id=entity_id,
                                   created_at=row[f'{how}_at'], user_name=row[f'{how}_by__username'] or 'system')
    return entries


def _name(changes):
    """Gives the entries that `_said` made of the records themselves those records' names: of the ones shown alone."""
    nameless = {}
    for model, *entries in changes:
        for entry in entries:
            if entry is not None and entry._state.adding:
                nameless.setdefault(model, {})[entry.entity_id] = entry
    for model, mine in nameless.items():
        for record in model.all_objects.filter(pk__in=mine):
            mine[str(record.pk)].entity_label = str(record)


def _log_url(user, entry):
    if not user.has_perm('core.view_auditlog'):
        return ''
    return f"{reverse('core:activity_log')}?{urlencode({'record': f'{entry.entity_type}:{entry.entity_id}'})}"
